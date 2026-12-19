import io
import secrets
from datetime import datetime, timedelta
from typing import Literal, Optional
import qrcode
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from app.auth import log_audit, require_roles
from app.database import get_db
from app.models import (
    CrossHospitalAccessLog,
    DoctorProfile,
    Hospital,
    LabReport,
    Medication,
    Patient,
    PatientAllergy,
    PatientHistoryEntry,
    PatientSharingConsent,
    Prescription,
    QRCodeRecord,
    SupportRequest,
    TreatmentNote,
    User,
    Visit,
)

router = APIRouter(prefix="/api", tags=["Module 3: Cross-Hospital QR & Clinical Records"])


class AllergyCreateRequest(BaseModel):
    allergen: str = Field(..., min_length=1, max_length=120)
    severity: Literal["Mild", "Moderate", "Severe", "Life-Threatening"] = "Moderate"
    reaction: Optional[str] = None


class MedicationItem(BaseModel):
    drug_name: str = Field(..., min_length=1, max_length=120)
    dosage: str = Field(..., min_length=1, max_length=80)
    frequency: str = Field(..., min_length=1, max_length=80)
    duration_days: int = Field(5, ge=1, le=365)
    is_high_risk: bool = False


class PrescriptionCreateRequest(BaseModel):
    visit_id: Optional[int] = None
    notes: Optional[str] = None
    medications: list[MedicationItem] = Field(..., min_length=1)


class LabReportCreateRequest(BaseModel):
    visit_id: Optional[int] = None
    test_name: str = Field(..., min_length=2, max_length=150)
    result_summary: str = Field(..., min_length=2, max_length=2000)
    file_url: Optional[str] = None
    is_critical: bool = False


class QRGenerateRequest(BaseModel):
    rotate: bool = False
    expires_in_days: Optional[int] = Field(default=365, ge=1, le=3650)


class QRScanRequest(BaseModel):
    qr_uid: str = Field(..., min_length=4, max_length=120)
    purpose: Literal["Emergency", "Consultation", "Transfer", "Verification"] = "Consultation"


class ConsentUpdateRequest(BaseModel):
    allow_cross_hospital_access: bool = True
    share_full_history: bool = True
    share_medications: bool = True
    share_lab_reports: bool = True
    emergency_override_allowed: bool = True


def ensure_patient_qr(db: Session, patient: Patient, created_by: Optional[int] = None, rotate: bool = False, expires_in_days: Optional[int] = 365) -> QRCodeRecord:
    if not rotate:
        existing = (
            db.query(QRCodeRecord)
            .filter(QRCodeRecord.entity_type == "patient", QRCodeRecord.patient_id == patient.id, QRCodeRecord.status == "active")
            .first()
        )
        if existing:
            return existing
    else:
        for old in db.query(QRCodeRecord).filter(QRCodeRecord.entity_type == "patient", QRCodeRecord.patient_id == patient.id, QRCodeRecord.status == "active").all():
            old.status = "revoked"
            old.revoked_at = datetime.now()

    qr = QRCodeRecord(
        qr_uid=f"TIQ-PQR-{secrets.token_hex(6).upper()}",
        entity_type="patient",
        patient_id=patient.id,
        hospital_id=patient.primary_hospital_id,
        status="active",
        expires_at=datetime.now() + timedelta(days=expires_in_days) if expires_in_days else None,
        created_by=created_by,
    )
    db.add(qr)
    db.flush()

    consent = db.query(PatientSharingConsent).filter(PatientSharingConsent.patient_id == patient.id).first()
    if not consent:
        db.add(PatientSharingConsent(patient_id=patient.id))
        db.flush()
    return qr


def _public_doctor_payload(profile: DoctorProfile, qr_uid: str, db: Session) -> dict:
    user = profile.user
    hosp = db.query(Hospital).filter(Hospital.id == profile.hospital_id).first()
    skills = [link.skill.name for link in profile.skill_links]
    return {
        "qr_uid": qr_uid,
        "doctor_id": user.id,
        "full_name": user.full_name,
        "specialization": profile.specialization,
        "skills": skills,
        "qualification": profile.qualification,
        "experience_years": profile.experience_years,
        "hospital_name": hosp.name if hosp else "TriageIQ Hospital",
        "department": profile.department,
        "availability_schedule": profile.availability_schedule,
        "availability_status": user.status,
        "consultation_fee": profile.consultation_fee,
        "profile_photo_url": profile.profile_photo_url,
    }


def _build_patient_summary_payload(db: Session, patient: Patient, qr_uid: str, consent: PatientSharingConsent, is_cross_hospital: bool, purpose: str) -> tuple[str, dict]:
    allergies = db.query(PatientAllergy).filter(PatientAllergy.patient_id == patient.id).order_by(PatientAllergy.id.desc()).all()
    visits = db.query(Visit).filter(Visit.patient_id == patient.id).order_by(Visit.id.desc()).all()
    critical_alerts = [
        f"Visit #{v.id}: {v.patient_status} ({v.status_reason or v.ai_severity or 'Alert'})"
        for v in visits
        if v.patient_status in {"Critical", "Deceased"} or v.ai_severity == "Serious"
    ]

    allow_cross = consent.allow_cross_hospital_access if consent else True
    emergency_ok = (purpose == "Emergency" and (consent.emergency_override_allowed if consent else True))
    restricted_cross = is_cross_hospital and not allow_cross and not emergency_ok

    profile_tab = {
        "patient_id": patient.id,
        "mrn": patient.mrn,
        "temp_token": patient.temp_token,
        "qr_uid": qr_uid,
        "full_name": patient.full_name,
        "age": patient.age,
        "gender": patient.gender,
        "blood_group": patient.blood_group,
        "emergency_contact_name": patient.emergency_contact_name or patient.guardian_name,
        "emergency_contact_phone": patient.emergency_contact_phone or patient.guardian_phone,
        "chronic_diseases": patient.chronic_diseases,
    }

    allergies_tab = {
        "allergies_summary": patient.allergies_summary,
        "allergies": [
            {"id": a.id, "allergen": a.allergen, "severity": a.severity, "reaction": a.reaction}
            for a in allergies
        ],
        "critical_alerts": critical_alerts,
        "high_risk_medications": [],
    }

    if restricted_cross:
        return "limited", {
            "consent_level": "limited",
            "restriction_notice": "Patient restricted cross-hospital sharing. Showing emergency identity & allergy alerts only.",
            "profile": profile_tab,
            "medical_history": [],
            "medications": [],
            "prescriptions": [],
            "lab_reports": [],
            "admission_history": [],
            "allergies_and_alerts": allergies_tab,
        }

    # Granular consent checks
    share_hist = True if not is_cross_hospital else (consent.share_full_history or emergency_ok)
    share_meds = True if not is_cross_hospital else (consent.share_medications or emergency_ok)
    share_labs = True if not is_cross_hospital else (consent.share_lab_reports or emergency_ok)

    med_rows = db.query(Medication).filter(Medication.patient_id == patient.id).order_by(Medication.id.desc()).all() if share_meds else []
    allergies_tab["high_risk_medications"] = [m.drug_name for m in med_rows if m.is_high_risk]

    history_entries = (
        db.query(PatientHistoryEntry)
        .filter(PatientHistoryEntry.patient_id == patient.id, PatientHistoryEntry.deleted_at.is_(None))
        .order_by(PatientHistoryEntry.id.desc())
        .all()
        if share_hist
        else []
    )
    notes = (
        db.query(TreatmentNote)
        .join(Visit, TreatmentNote.visit_id == Visit.id)
        .filter(Visit.patient_id == patient.id)
        .order_by(TreatmentNote.id.desc())
        .all()
        if share_hist
        else []
    )

    prescriptions = (
        db.query(Prescription).filter(Prescription.patient_id == patient.id).order_by(Prescription.id.desc()).all()
        if share_meds
        else []
    )
    lab_reports = (
        db.query(LabReport).filter(LabReport.patient_id == patient.id).order_by(LabReport.id.desc()).all()
        if share_labs
        else []
    )
    support_labs = (
        db.query(SupportRequest)
        .join(Visit, SupportRequest.visit_id == Visit.id)
        .filter(Visit.patient_id == patient.id, SupportRequest.status == "completed")
        .all()
        if share_labs
        else []
    )

    consent_level = "full" if (share_hist and share_meds and share_labs) else "limited"
    return consent_level, {
        "consent_level": consent_level,
        "restriction_notice": None,
        "profile": profile_tab,
        "medical_history": [
            {"type": e.entry_type, "summary": e.summary, "details": e.details, "date": e.recorded_at.strftime("%Y-%m-%d %H:%M")}
            for e in history_entries
        ] + [
            {"type": n.note_type, "summary": n.content, "doctor": n.doctor.full_name if n.doctor else "Doctor", "date": n.created_at.strftime("%Y-%m-%d %H:%M")}
            for n in notes
        ],
        "medications": [
            {
                "drug_name": m.drug_name,
                "dosage": m.dosage,
                "frequency": m.frequency,
                "duration_days": m.duration_days,
                "is_high_risk": m.is_high_risk,
                "status": m.status,
            }
            for m in med_rows
        ],
        "prescriptions": [
            {
                "id": pr.id,
                "notes": pr.notes,
                "prescribed_at": pr.prescribed_at.strftime("%Y-%m-%d %H:%M"),
                "items": [{"drug_name": m.drug_name, "dosage": m.dosage, "frequency": m.frequency} for m in pr.medications],
            }
            for pr in prescriptions
        ],
        "lab_reports": [
            {"test_name": lr.test_name, "result_summary": lr.result_summary, "is_critical": lr.is_critical, "date": lr.reported_at.strftime("%Y-%m-%d %H:%M")}
            for lr in lab_reports
        ] + [
            {"test_name": sr.service_type, "result_summary": sr.result_notes or sr.details, "is_critical": sr.critical_finding, "date": sr.completed_at.strftime("%Y-%m-%d %H:%M") if sr.completed_at else ""}
            for sr in support_labs
        ],
        "admission_history": [
            {
                "visit_id": v.id,
                "stage": v.stage,
                "patient_status": v.patient_status,
                "department": v.routed_department,
                "bed_code": v.assigned_bed.bed_code if v.assigned_bed else None,
                "admitted_at": v.admitted_at.strftime("%Y-%m-%d %H:%M"),
                "discharged_at": v.discharged_at.strftime("%Y-%m-%d %H:%M") if v.discharged_at else None,
                "discharge_summary": v.discharge_summary,
            }
            for v in visits
        ] if share_hist else [],
        "allergies_and_alerts": allergies_tab,
    }


# --- Allergies, Prescriptions, Medications, Lab Reports ---
@router.post("/patients/{patient_id}/allergies")
def add_patient_allergy(
    patient_id: int,
    body: AllergyCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("doctor", "reception", "admin")),
):
    if not db.query(Patient).filter(Patient.id == patient_id).first():
        raise HTTPException(status_code=404, detail="Patient not found")
    a = PatientAllergy(patient_id=patient_id, allergen=body.allergen.strip(), severity=body.severity, reaction=body.reaction, recorded_by=current_user.id)
    db.add(a)
    db.commit()
    db.refresh(a)
    return {"id": a.id, "allergen": a.allergen, "severity": a.severity}


@router.get("/patients/{patient_id}/allergies")
def list_patient_allergies(
    patient_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("doctor", "reception", "scan_staff", "lab_staff", "admin")),
):
    rows = db.query(PatientAllergy).filter(PatientAllergy.patient_id == patient_id).all()
    return [{"id": a.id, "allergen": a.allergen, "severity": a.severity, "reaction": a.reaction} for a in rows]


@router.post("/patients/{patient_id}/prescriptions")
def create_prescription(
    patient_id: int,
    body: PrescriptionCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("doctor", "admin")),
):
    if not db.query(Patient).filter(Patient.id == patient_id).first():
        raise HTTPException(status_code=404, detail="Patient not found")
    pr = Prescription(visit_id=body.visit_id, patient_id=patient_id, doctor_id=current_user.id, hospital_id=current_user.hospital_id, notes=body.notes)
    db.add(pr)
    db.flush()
    for item in body.medications:
        db.add(Medication(
            prescription_id=pr.id,
            patient_id=patient_id,
            drug_name=item.drug_name,
            dosage=item.dosage,
            frequency=item.frequency,
            duration_days=item.duration_days,
            is_high_risk=item.is_high_risk,
        ))
    log_audit(db, current_user, "CREATE_PRESCRIPTION", "prescriptions", str(pr.id), f"patient_id={patient_id}")
    db.commit()
    return {"prescription_id": pr.id, "medication_count": len(body.medications)}


@router.post("/patients/{patient_id}/lab-reports")
def add_lab_report(
    patient_id: int,
    body: LabReportCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("lab_staff", "doctor", "admin")),
):
    if not db.query(Patient).filter(Patient.id == patient_id).first():
        raise HTTPException(status_code=404, detail="Patient not found")
    lr = LabReport(
        visit_id=body.visit_id,
        patient_id=patient_id,
        hospital_id=current_user.hospital_id,
        test_name=body.test_name,
        result_summary=body.result_summary,
        file_url=body.file_url,
        is_critical=body.is_critical,
        verified_by=current_user.id,
    )
    db.add(lr)
    db.commit()
    db.refresh(lr)
    return {"id": lr.id, "test_name": lr.test_name, "is_critical": lr.is_critical}


# --- QR Generation, Revocation & Image ---
@router.post("/qr/patient/{patient_id}/generate")
def generate_patient_qr(
    patient_id: int,
    body: QRGenerateRequest = QRGenerateRequest(),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception", "doctor", "admin")),
):
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    qr = ensure_patient_qr(db, patient, created_by=current_user.id, rotate=body.rotate, expires_in_days=body.expires_in_days)
    log_audit(db, current_user, "GENERATE_PATIENT_QR", "qr_codes", qr.qr_uid, f"patient_id={patient.id}, rotate={body.rotate}")
    db.commit()
    return {
        "qr_uid": qr.qr_uid,
        "status": qr.status,
        "image_url": f"/api/qr/image/{qr.qr_uid}",
        "expires_at": qr.expires_at.strftime("%Y-%m-%d") if qr.expires_at else None,
    }


@router.post("/qr/doctor/{doctor_id}/generate")
def generate_doctor_qr(
    doctor_id: int,
    body: QRGenerateRequest = QRGenerateRequest(),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "doctor")),
):
    if current_user.role == "doctor" and current_user.id != doctor_id:
        raise HTTPException(status_code=403, detail="Doctors can only generate their own QR code.")
    profile = db.query(DoctorProfile).filter(DoctorProfile.user_id == doctor_id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Doctor profile not found")

    if body.rotate:
        for old in db.query(QRCodeRecord).filter(QRCodeRecord.entity_type == "doctor", QRCodeRecord.doctor_profile_id == profile.id, QRCodeRecord.status == "active").all():
            old.status = "revoked"
            old.revoked_at = datetime.now()
    else:
        existing = db.query(QRCodeRecord).filter(QRCodeRecord.entity_type == "doctor", QRCodeRecord.doctor_profile_id == profile.id, QRCodeRecord.status == "active").first()
        if existing:
            return {"qr_uid": existing.qr_uid, "status": existing.status, "image_url": f"/api/qr/image/{existing.qr_uid}"}

    qr = QRCodeRecord(
        qr_uid=f"TIQ-DQR-{secrets.token_hex(6).upper()}",
        entity_type="doctor",
        doctor_profile_id=profile.id,
        hospital_id=profile.hospital_id,
        status="active",
        expires_at=datetime.now() + timedelta(days=body.expires_in_days) if body.expires_in_days else None,
        created_by=current_user.id,
    )
    db.add(qr)
    db.flush()
    log_audit(db, current_user, "GENERATE_DOCTOR_QR", "qr_codes", qr.qr_uid, f"doctor_id={doctor_id}")
    db.commit()
    return {"qr_uid": qr.qr_uid, "status": qr.status, "image_url": f"/api/qr/image/{qr.qr_uid}"}


@router.post("/qr/{qr_uid}/revoke")
def revoke_qr_code(
    qr_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "reception")),
):
    qr = db.query(QRCodeRecord).filter(QRCodeRecord.qr_uid == qr_uid.strip()).first()
    if not qr:
        raise HTTPException(status_code=404, detail="QR record not found")
    qr.status = "revoked"
    qr.revoked_at = datetime.now()
    log_audit(db, current_user, "REVOKE_QR", "qr_codes", qr.qr_uid, "Revoked")
    db.commit()
    return {"qr_uid": qr.qr_uid, "status": qr.status}


@router.get("/qr/image/{qr_uid}")
def get_qr_png(qr_uid: str):
    cleaned = qr_uid.strip()
    if not cleaned or len(cleaned) > 80:
        raise HTTPException(status_code=400, detail="Invalid QR UID")
    img = qrcode.make(cleaned)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return StreamingResponse(buf, media_type="image/png")


@router.get("/qr/doctor/public/{qr_uid}")
def get_doctor_public_qr_profile(qr_uid: str, db: Session = Depends(get_db)):
    qr = db.query(QRCodeRecord).filter(QRCodeRecord.qr_uid == qr_uid.strip(), QRCodeRecord.entity_type == "doctor").first()
    if not qr:
        raise HTTPException(status_code=404, detail="Doctor QR code not found")
    if qr.status == "revoked":
        raise HTTPException(status_code=403, detail="Doctor QR code has been revoked")
    if qr.expires_at and qr.expires_at < datetime.now():
        qr.status = "expired"
        db.commit()
        raise HTTPException(status_code=410, detail="Doctor QR code has expired")

    profile = db.query(DoctorProfile).filter(DoctorProfile.id == qr.doctor_profile_id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Doctor profile missing")
    return _public_doctor_payload(profile, qr.qr_uid, db)


# --- Cross-Hospital QR Scan & Consent ---
@router.post("/qr/scan")
def scan_qr_code(
    body: QRScanRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "doctor", "reception", "scan_staff", "lab_staff", "hospital_staff")),
):
    uid = body.qr_uid.strip()
    qr = db.query(QRCodeRecord).filter(QRCodeRecord.qr_uid == uid).first()

    # Also support direct lookup if staff scanned an MRN or temp_token QR sticker
    if not qr:
        patient_match = db.query(Patient).filter((Patient.mrn == uid) | (Patient.temp_token == uid)).first()
        if patient_match:
            qr = ensure_patient_qr(db, patient_match, created_by=current_user.id)
        else:
            raise HTTPException(status_code=404, detail="Invalid or unknown QR code")

    if qr.status == "revoked":
        raise HTTPException(status_code=403, detail="This QR code has been revoked")
    if qr.expires_at and qr.expires_at < datetime.now():
        qr.status = "expired"
        db.commit()
        raise HTTPException(status_code=410, detail="This QR code has expired")

    if qr.entity_type == "doctor":
        profile = db.query(DoctorProfile).filter(DoctorProfile.id == qr.doctor_profile_id).first()
        if not profile:
            raise HTTPException(status_code=404, detail="Doctor profile not found")
        return {"entity_type": "doctor", "doctor": _public_doctor_payload(profile, qr.qr_uid, db)}

    patient = db.query(Patient).filter(Patient.id == qr.patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient record not found")

    consent = db.query(PatientSharingConsent).filter(PatientSharingConsent.patient_id == patient.id).first()
    is_cross_hospital = (
        patient.primary_hospital_id is not None
        and current_user.hospital_id is not None
        and patient.primary_hospital_id != current_user.hospital_id
    )

    consent_level, summary = _build_patient_summary_payload(
        db, patient, qr.qr_uid, consent, is_cross_hospital, body.purpose
    )

    access_log = CrossHospitalAccessLog(
        qr_uid=qr.qr_uid,
        patient_id=patient.id,
        scanning_hospital_id=current_user.hospital_id,
        scanned_by_user_id=current_user.id,
        purpose=body.purpose,
        consent_level_granted=consent_level,
    )
    db.add(access_log)
    log_audit(
        db,
        current_user,
        "QR_SCAN_ACCESS",
        "patients",
        str(patient.id),
        f"qr={qr.qr_uid}, cross_hospital={is_cross_hospital}, consent={consent_level}, purpose={body.purpose}",
    )
    db.commit()
    return {"entity_type": "patient", "is_cross_hospital": is_cross_hospital, **summary}


@router.get("/patients/{patient_id}/consent")
def get_patient_consent(
    patient_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "reception", "doctor")),
):
    c = db.query(PatientSharingConsent).filter(PatientSharingConsent.patient_id == patient_id).first()
    if not c:
        return {
            "patient_id": patient_id,
            "allow_cross_hospital_access": True,
            "share_full_history": True,
            "share_medications": True,
            "share_lab_reports": True,
            "emergency_override_allowed": True,
        }
    return {
        "patient_id": c.patient_id,
        "allow_cross_hospital_access": c.allow_cross_hospital_access,
        "share_full_history": c.share_full_history,
        "share_medications": c.share_medications,
        "share_lab_reports": c.share_lab_reports,
        "emergency_override_allowed": c.emergency_override_allowed,
    }


@router.put("/patients/{patient_id}/consent")
def update_patient_consent(
    patient_id: int,
    body: ConsentUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "reception", "doctor")),
):
    if not db.query(Patient).filter(Patient.id == patient_id).first():
        raise HTTPException(status_code=404, detail="Patient not found")
    c = db.query(PatientSharingConsent).filter(PatientSharingConsent.patient_id == patient_id).first()
    if not c:
        c = PatientSharingConsent(patient_id=patient_id)
        db.add(c)
    c.allow_cross_hospital_access = body.allow_cross_hospital_access
    c.share_full_history = body.share_full_history
    c.share_medications = body.share_medications
    c.share_lab_reports = body.share_lab_reports
    c.emergency_override_allowed = body.emergency_override_allowed
    c.updated_at = datetime.now()
    log_audit(db, current_user, "UPDATE_SHARING_CONSENT", "patients", str(patient_id), f"allow_cross={body.allow_cross_hospital_access}")
    db.commit()
    return {"message": "Patient sharing consent updated", "patient_id": patient_id, "allow_cross_hospital_access": c.allow_cross_hospital_access}


@router.get("/qr/access-logs")
def list_qr_access_logs(
    patient_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "doctor", "reception")),
):
    q = db.query(CrossHospitalAccessLog)
    if patient_id is not None:
        q = q.filter(CrossHospitalAccessLog.patient_id == patient_id)
    rows = q.order_by(CrossHospitalAccessLog.id.desc()).limit(100).all()
    out = []
    for r in rows:
        staff = db.query(User).filter(User.id == r.scanned_by_user_id).first()
        hosp = db.query(Hospital).filter(Hospital.id == r.scanning_hospital_id).first() if r.scanning_hospital_id else None
        p = db.query(Patient).filter(Patient.id == r.patient_id).first()
        out.append({
            "id": r.id,
            "qr_uid": r.qr_uid,
            "patient_id": r.patient_id,
            "patient_name": p.full_name if p else "Patient",
            "scanning_hospital": hosp.name if hosp else "Primary Hospital",
            "scanned_by": staff.full_name if staff else "Staff",
            "purpose": r.purpose,
            "consent_level_granted": r.consent_level_granted,
            "accessed_at": r.accessed_at.strftime("%Y-%m-%d %H:%M:%S"),
        })
    return out
