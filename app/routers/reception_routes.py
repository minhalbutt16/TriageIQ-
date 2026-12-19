import io
import secrets
from typing import Optional
import qrcode
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session
from app.auth import log_audit, require_roles
from app.database import get_db
from app.models import Patient, QRCodeRecord, User, Visit
from app.routers.qr_clinical_routes import ensure_patient_qr
from app.ws import manager

router = APIRouter(prefix="/api/reception", tags=["Step 1: Entry & Reception"])


class RegisterPatientRequest(BaseModel):
    full_name: str = Field(..., min_length=1, max_length=120)
    age: Optional[int] = Field(default=None, ge=0, le=130)
    gender: Optional[str] = "Male"
    blood_group: Optional[str] = None
    cnic: Optional[str] = Field(default=None, max_length=30)
    patient_phone: Optional[str] = Field(default=None, max_length=30)
    arrival_mode: str = "Walk-in"  # Walk-in or 1122 Ambulance
    chief_complaint: Optional[str] = None
    guardian_name: Optional[str] = None
    guardian_age: Optional[int] = Field(default=None, ge=0, le=130)
    guardian_blood_group: Optional[str] = None
    guardian_address: Optional[str] = None
    guardian_phone: Optional[str] = None
    send_to_scan_now: bool = True


class UrgentBypassRequest(BaseModel):
    arrival_mode: str = "1122 Ambulance"
    bypass_reason: str = "Unconscious / No Guardian"
    full_name: Optional[str] = None
    chief_complaint: Optional[str] = None


class RevisitRequest(BaseModel):
    arrival_mode: str = "Walk-in"
    chief_complaint: Optional[str] = None
    send_to_scan_now: bool = True


class UpdatePatientGuardianRequest(BaseModel):
    full_name: Optional[str] = Field(default=None, max_length=120)
    age: Optional[int] = Field(default=None, ge=0, le=130)
    gender: Optional[str] = None
    blood_group: Optional[str] = None
    cnic: Optional[str] = Field(default=None, max_length=30)
    patient_phone: Optional[str] = Field(default=None, max_length=30)
    guardian_name: Optional[str] = None
    guardian_age: Optional[int] = Field(default=None, ge=0, le=130)
    guardian_blood_group: Optional[str] = None
    guardian_address: Optional[str] = None
    guardian_phone: Optional[str] = None


def _generate_temp_token() -> str:
    return f"TMP-{secrets.token_hex(3).upper()}"


def _serialize_visit(v: Visit, db: Optional[Session] = None) -> dict:
    p = v.patient
    qr_uid = None
    if db is not None:
        qr = db.query(QRCodeRecord).filter(
            QRCodeRecord.entity_type == "patient",
            QRCodeRecord.patient_id == p.id,
            QRCodeRecord.status == "active",
        ).first()
        if qr:
            qr_uid = qr.qr_uid
    return {
        "visit_id": v.id,
        "patient_id": p.id,
        "temp_token": p.temp_token,
        "mrn": p.mrn,
        "patient_qr_uid": qr_uid,
        "full_name": p.full_name,
        "age": p.age,
        "gender": p.gender,
        "blood_group": p.blood_group,
        "cnic": p.cnic,
        "patient_phone": p.patient_phone,
        "arrival_mode": p.arrival_mode,
        "is_urgent_bypass": p.is_urgent_bypass,
        "bypass_reason": p.bypass_reason,
        "guardian_name": p.guardian_name,
        "guardian_age": p.guardian_age,
        "guardian_blood_group": p.guardian_blood_group,
        "guardian_address": p.guardian_address,
        "guardian_phone": p.guardian_phone,
        "chief_complaint": v.chief_complaint,
        "stage": v.stage,
        "ai_severity": v.ai_severity,
        "routed_department": v.routed_department,
        "bed_code": v.assigned_bed.bed_code if v.assigned_bed else None,
        "bed_warning": v.bed_warning,
        "doctor_name": v.assigned_doctor.full_name if v.assigned_doctor else None,
        "admitted_at": v.admitted_at.strftime("%Y-%m-%d %H:%M"),
    }


@router.post("/register")
def register_patient(
    body: RegisterPatientRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception")),
):
    token = _generate_temp_token()
    patient = Patient(
        primary_hospital_id=current_user.hospital_id,
        temp_token=token,
        full_name=body.full_name.strip(),
        age=body.age,
        gender=body.gender,
        blood_group=body.blood_group,
        cnic=body.cnic.strip() if body.cnic else None,
        patient_phone=body.patient_phone.strip() if body.patient_phone else None,
        arrival_mode=body.arrival_mode,
        is_urgent_bypass=False,
        guardian_name=body.guardian_name,
        guardian_age=body.guardian_age,
        guardian_blood_group=body.guardian_blood_group,
        guardian_address=body.guardian_address,
        guardian_phone=body.guardian_phone,
    )
    db.add(patient)
    db.flush()
    ensure_patient_qr(db, patient, created_by=current_user.id)

    visit = Visit(
        hospital_id=current_user.hospital_id,
        patient_id=patient.id,
        stage="in_scan_room" if body.send_to_scan_now else "registered",
        patient_status="Registered",
        chief_complaint=body.chief_complaint,
    )
    db.add(visit)
    log_audit(db, current_user, "REGISTER_PATIENT", "visit", str(visit.id), f"token={token}")
    db.commit()
    db.refresh(visit)
    return _serialize_visit(visit, db)


@router.post("/urgent-bypass")
async def urgent_bypass(
    body: UrgentBypassRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception", "scan_staff")),
):
    token = _generate_temp_token()
    reason = (body.bypass_reason or "Unconscious / No Guardian").strip()
    default_name = body.full_name.strip() if body.full_name else f"Emergency Patient ({reason})"
    default_complaint = (
        body.chief_complaint.strip()
        if body.chief_complaint
        else f"Auto-QR Bypass ({reason}) — Immediate Scan Room Assessment"
    )

    patient = Patient(
        primary_hospital_id=current_user.hospital_id,
        temp_token=token,
        full_name=default_name,
        arrival_mode=body.arrival_mode,
        is_urgent_bypass=True,
        bypass_reason=reason,
    )
    db.add(patient)
    db.flush()
    ensure_patient_qr(db, patient, created_by=current_user.id)

    visit = Visit(
        hospital_id=current_user.hospital_id,
        patient_id=patient.id,
        stage="in_scan_room",
        patient_status="Registered",
        chief_complaint=default_complaint,
    )
    db.add(visit)
    db.flush()
    log_audit(db, current_user, "URGENT_AUTO_QR", "visit", str(visit.id), f"token={token}, reason={reason}")
    db.commit()
    db.refresh(visit)

    await manager.broadcast({
        "type": "urgent_arrival",
        "visit_id": visit.id,
        "temp_token": token,
        "reason": reason,
        "message": f"AUTO-QR PRIORITY ({reason}): {token} sent straight to Scan Room!",
    })
    return _serialize_visit(visit, db)


@router.get("/patients/search")
def search_existing_patients(
    q: str = Query(..., min_length=2, max_length=60),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception", "scan_staff", "doctor")),
):
    term = q.strip()
    pattern = f"%{term}%"
    patients = (
        db.query(Patient)
        .filter(
            or_(
                Patient.mrn.ilike(pattern),
                Patient.temp_token.ilike(pattern),
                Patient.cnic.ilike(pattern),
                Patient.patient_phone.ilike(pattern),
                Patient.guardian_phone.ilike(pattern),
                Patient.full_name.ilike(pattern),
            )
        )
        .order_by(Patient.id.desc())
        .limit(15)
        .all()
    )
    return [
        {
            "patient_id": p.id,
            "mrn": p.mrn,
            "temp_token": p.temp_token,
            "full_name": p.full_name,
            "age": p.age,
            "gender": p.gender,
            "blood_group": p.blood_group,
            "cnic": p.cnic,
            "patient_phone": p.patient_phone,
            "guardian_name": p.guardian_name,
            "guardian_phone": p.guardian_phone,
            "total_visits": len(p.visits),
        }
        for p in patients
    ]


@router.post("/visits/revisit/{patient_id}")
def create_repeat_visit(
    patient_id: int,
    body: RevisitRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception")),
):
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")

    # Assign fresh temporary entry token for this new visit while keeping existing MRN
    patient.temp_token = _generate_temp_token()
    patient.arrival_mode = body.arrival_mode
    visit = Visit(
        hospital_id=current_user.hospital_id,
        patient_id=patient.id,
        stage="in_scan_room" if body.send_to_scan_now else "registered",
        chief_complaint=body.chief_complaint or "Repeat visit",
    )
    db.add(visit)
    db.flush()
    log_audit(db, current_user, "REPEAT_VISIT", "visit", str(visit.id), f"mrn={patient.mrn}")
    db.commit()
    db.refresh(visit)
    return _serialize_visit(visit)


@router.post("/visits/{visit_id}/send-to-scan")
def send_to_scan(
    visit_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception")),
):
    visit = db.query(Visit).filter(Visit.id == visit_id).first()
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")
    visit.stage = "in_scan_room"
    db.commit()
    return _serialize_visit(visit)


@router.put("/patients/{patient_id}")
def update_patient_guardian(
    patient_id: int,
    body: UpdatePatientGuardianRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception")),
):
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")

    for field, value in body.model_dump(exclude_unset=True).items():
        if value is not None and value != "":
            setattr(patient, field, value)

    log_audit(db, current_user, "UPDATE_PATIENT_DETAILS", "patient", str(patient.id), patient.temp_token)
    db.commit()
    return {"message": "Patient and guardian details updated", "temp_token": patient.temp_token}


@router.get("/visits")
def list_all_visits(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception", "scan_staff", "lab_staff", "doctor")),
):
    visits = db.query(Visit).order_by(Visit.id.desc()).offset(offset).limit(limit).all()
    return [_serialize_visit(v, db) for v in visits]


@router.get("/qr/{code}")
def get_qr_code(code: str):
    cleaned = code.strip()
    if not cleaned or len(cleaned) > 64:
        raise HTTPException(status_code=400, detail="Invalid QR code identifier")
    img = qrcode.make(cleaned)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return StreamingResponse(buf, media_type="image/png")
