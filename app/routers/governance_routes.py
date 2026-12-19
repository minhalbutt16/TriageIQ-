from datetime import datetime
from typing import Any, Literal, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session
from app.auth import log_audit, require_roles
from app.database import get_db
from app.models import (
    Appointment,
    Bed,
    CrossHospitalAccessLog,
    DataCorrectionRequest,
    DeletionRequest,
    DoctorAlert,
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
    VitalScan,
)
from app.ws import manager

router = APIRouter(prefix="/api", tags=["Module 2: Governance, Appointments & Statuses"])


class HistoryEntryCreate(BaseModel):
    visit_id: Optional[int] = None
    entry_type: Literal["Diagnosis", "Procedure", "History", "Note"] = "History"
    summary: str = Field(..., min_length=2, max_length=250)
    details: Optional[str] = None


class DeletionRequestCreate(BaseModel):
    patient_id: int
    target_table: Literal["patient_history_entries", "treatment_notes"]
    target_record_id: int
    reason: str = Field(..., min_length=3, max_length=1000)


class DeletionReviewRequest(BaseModel):
    decision: Literal["approve", "reject"]
    confirm: bool = False
    review_notes: Optional[str] = None


class DataCorrectionCreate(BaseModel):
    target_table: Literal["patients", "visits"]
    target_record_id: int
    wrong_data: str = Field(..., min_length=2, max_length=2000)
    correct_data: str = Field(..., min_length=2, max_length=2000)
    reason: str = Field(..., min_length=3, max_length=1000)


class DataCorrectionResolve(BaseModel):
    status: Literal["Approved", "Rejected", "Corrected"]
    review_notes: Optional[str] = None
    apply_fields: Optional[dict[str, Any]] = None


class AdminEditPatientRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=1000)
    full_name: Optional[str] = None
    age: Optional[int] = Field(default=None, ge=0, le=130)
    gender: Optional[str] = None
    blood_group: Optional[str] = None
    cnic: Optional[str] = None
    patient_phone: Optional[str] = None
    guardian_name: Optional[str] = None
    guardian_phone: Optional[str] = None
    guardian_address: Optional[str] = None
    allergies_summary: Optional[str] = None
    chronic_diseases: Optional[str] = None


class AdminEditVisitRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=1000)
    routed_department: Optional[Literal["OPD", "OT", "ICU"]] = None
    assigned_doctor_id: Optional[int] = None
    chief_complaint: Optional[str] = None
    discharge_summary: Optional[str] = None
    stage: Optional[str] = None
    patient_status: Optional[Literal["Registered", "Admitted", "Under Treatment", "Critical", "Discharged", "Deceased", "Transferred"]] = None


class AdminEditHistoryRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=1000)
    title: Optional[str] = Field(default=None, max_length=60)
    summary_or_content: str = Field(..., min_length=2, max_length=4000)
    details: Optional[str] = None


class AppointmentCreateRequest(BaseModel):
    patient_id: int
    doctor_id: int
    hospital_id: Optional[int] = None
    scheduled_at: str  # ISO datetime e.g. 2026-12-05T10:30:00
    reason: Optional[str] = None


class AppointmentStatusUpdate(BaseModel):
    status: Literal["scheduled", "checked_in", "completed", "cancelled", "no_show"]


class VisitStatusUpdateRequest(BaseModel):
    patient_status: Literal["Admitted", "Under Treatment", "Critical", "Discharged", "Deceased", "Transferred"]
    reason: Optional[str] = None
    confirm: bool = False


def _apply_patient_fields(patient: Patient, fields: dict[str, Any]) -> None:
    allowed = {
        "full_name", "age", "gender", "blood_group", "cnic", "patient_phone",
        "guardian_name", "guardian_age", "guardian_blood_group", "guardian_address",
        "guardian_phone", "allergies_summary", "chronic_diseases",
    }
    for k, v in fields.items():
        if k in allowed and v is not None:
            setattr(patient, k, v)


def _apply_visit_fields(visit: Visit, fields: dict[str, Any]) -> None:
    allowed = {"routed_department", "assigned_doctor_id", "chief_complaint", "discharge_summary", "stage", "patient_status"}
    for k, v in fields.items():
        if k in allowed and v is not None:
            setattr(visit, k, v)


def _delete_visit_cascade(db: Session, visit: Visit) -> None:
    if visit.assigned_bed_id:
        bed = db.query(Bed).filter(Bed.id == visit.assigned_bed_id).first()
        if bed:
            other_active = (
                db.query(Visit)
                .filter(Visit.assigned_bed_id == bed.id, Visit.id != visit.id, Visit.stage != "discharged")
                .count()
            )
            if other_active == 0:
                bed.is_occupied = False
        visit.assigned_bed_id = None

    db.query(VitalScan).filter(VitalScan.visit_id == visit.id).delete(synchronize_session=False)
    db.query(SupportRequest).filter(SupportRequest.visit_id == visit.id).delete(synchronize_session=False)
    db.query(DoctorAlert).filter(DoctorAlert.visit_id == visit.id).delete(synchronize_session=False)
    db.query(TreatmentNote).filter(TreatmentNote.visit_id == visit.id).delete(synchronize_session=False)
    db.query(PatientHistoryEntry).filter(PatientHistoryEntry.visit_id == visit.id).update({"visit_id": None}, synchronize_session=False)
    db.query(Prescription).filter(Prescription.visit_id == visit.id).update({"visit_id": None}, synchronize_session=False)
    db.query(LabReport).filter(LabReport.visit_id == visit.id).update({"visit_id": None}, synchronize_session=False)
    db.delete(visit)


def _delete_patient_cascade(db: Session, patient: Patient) -> None:
    for v in list(db.query(Visit).filter(Visit.patient_id == patient.id).all()):
        _delete_visit_cascade(db, v)
    db.query(Medication).filter(Medication.patient_id == patient.id).delete(synchronize_session=False)
    db.query(Prescription).filter(Prescription.patient_id == patient.id).delete(synchronize_session=False)
    db.query(LabReport).filter(LabReport.patient_id == patient.id).delete(synchronize_session=False)
    db.query(PatientAllergy).filter(PatientAllergy.patient_id == patient.id).delete(synchronize_session=False)
    db.query(PatientHistoryEntry).filter(PatientHistoryEntry.patient_id == patient.id).delete(synchronize_session=False)
    db.query(Appointment).filter(Appointment.patient_id == patient.id).delete(synchronize_session=False)
    db.query(DeletionRequest).filter(DeletionRequest.patient_id == patient.id).delete(synchronize_session=False)
    db.query(QRCodeRecord).filter(QRCodeRecord.patient_id == patient.id).delete(synchronize_session=False)
    db.query(PatientSharingConsent).filter(PatientSharingConsent.patient_id == patient.id).delete(synchronize_session=False)
    db.query(CrossHospitalAccessLog).filter(CrossHospitalAccessLog.patient_id == patient.id).delete(synchronize_session=False)
    db.delete(patient)


# --- Patient History Timeline ---
@router.get("/patients/{patient_id}/history")
def get_patient_history(
    patient_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "reception", "doctor", "scan_staff", "lab_staff", "hospital_staff")),
):
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")

    entries = (
        db.query(PatientHistoryEntry)
        .filter(PatientHistoryEntry.patient_id == patient_id, PatientHistoryEntry.deleted_at.is_(None))
        .order_by(PatientHistoryEntry.id.desc())
        .all()
    )
    notes = (
        db.query(TreatmentNote)
        .join(Visit, TreatmentNote.visit_id == Visit.id)
        .filter(Visit.patient_id == patient_id)
        .order_by(TreatmentNote.id.desc())
        .all()
    )
    return {
        "patient_id": patient_id,
        "history_entries": [
            {
                "id": e.id,
                "target_table": "patient_history_entries",
                "entry_type": e.entry_type,
                "summary": e.summary,
                "details": e.details,
                "recorded_at": e.recorded_at.strftime("%Y-%m-%d %H:%M"),
            }
            for e in entries
        ],
        "treatment_notes": [
            {
                "id": n.id,
                "target_table": "treatment_notes",
                "visit_id": n.visit_id,
                "note_type": n.note_type,
                "content": n.content,
                "doctor_name": n.doctor.full_name if n.doctor else "Doctor",
                "created_at": n.created_at.strftime("%Y-%m-%d %H:%M"),
            }
            for n in notes
        ],
    }


@router.post("/patients/{patient_id}/history")
def add_patient_history_entry(
    patient_id: int,
    body: HistoryEntryCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("doctor", "admin")),
):
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    entry = PatientHistoryEntry(
        patient_id=patient_id,
        visit_id=body.visit_id,
        hospital_id=current_user.hospital_id,
        recorded_by=current_user.id,
        entry_type=body.entry_type,
        summary=body.summary.strip(),
        details=body.details,
    )
    db.add(entry)
    db.flush()
    log_audit(db, current_user, "ADD_HISTORY_ENTRY", "patient_history_entries", str(entry.id), body.summary)
    db.commit()
    db.refresh(entry)
    return {
        "id": entry.id,
        "entry_type": entry.entry_type,
        "summary": entry.summary,
        "details": entry.details,
        "recorded_at": entry.recorded_at.strftime("%Y-%m-%d %H:%M"),
    }


# --- Controlled Patient History Deletion ---
@router.post("/governance/deletions")
def submit_deletion_request(
    body: DeletionRequestCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception", "doctor", "admin")),
):
    patient = db.query(Patient).filter(Patient.id == body.patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")

    if body.target_table == "patient_history_entries":
        rec = db.query(PatientHistoryEntry).filter(
            PatientHistoryEntry.id == body.target_record_id,
            PatientHistoryEntry.patient_id == body.patient_id,
            PatientHistoryEntry.deleted_at.is_(None),
        ).first()
    else:
        rec = db.query(TreatmentNote).filter(TreatmentNote.id == body.target_record_id).first()

    if not rec:
        raise HTTPException(status_code=404, detail="Target history record not found")

    req = DeletionRequest(
        hospital_id=current_user.hospital_id,
        patient_id=body.patient_id,
        target_table=body.target_table,
        target_record_id=body.target_record_id,
        requested_by=current_user.id,
        reason=body.reason.strip(),
        status="Pending",
    )
    db.add(req)
    db.flush()
    log_audit(db, current_user, "REQUEST_HISTORY_DELETION", body.target_table, str(body.target_record_id), reason=body.reason)
    db.commit()
    db.refresh(req)
    return {
        "id": req.id,
        "status": req.status,
        "message": "Deletion request submitted for Admin approval.",
    }


@router.get("/governance/deletions")
def list_deletion_requests(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "reception")),
):
    q = db.query(DeletionRequest)
    if current_user.role == "reception":
        q = q.filter(DeletionRequest.requested_by == current_user.id)
    rows = q.order_by(DeletionRequest.id.desc()).limit(100).all()
    out = []
    for r in rows:
        requester = db.query(User).filter(User.id == r.requested_by).first()
        reviewer = db.query(User).filter(User.id == r.reviewed_by).first() if r.reviewed_by else None
        patient = db.query(Patient).filter(Patient.id == r.patient_id).first()
        out.append({
            "id": r.id,
            "patient_id": r.patient_id,
            "patient_name": patient.full_name if patient else "Unknown",
            "target_table": r.target_table,
            "target_record_id": r.target_record_id,
            "reason": r.reason,
            "status": r.status,
            "requested_by": requester.full_name if requester else "Staff",
            "reviewed_by": reviewer.full_name if reviewer else None,
            "review_notes": r.review_notes,
            "created_at": r.created_at.strftime("%Y-%m-%d %H:%M"),
            "reviewed_at": r.reviewed_at.strftime("%Y-%m-%d %H:%M") if r.reviewed_at else None,
        })
    return out


def _execute_history_delete(db: Session, target_table: str, target_record_id: int, admin_user: User, reason: str):
    if target_table == "patient_history_entries":
        rec = db.query(PatientHistoryEntry).filter(PatientHistoryEntry.id == target_record_id).first()
        if not rec:
            raise HTTPException(status_code=404, detail="History record not found")
        before = {"id": rec.id, "summary": rec.summary, "details": rec.details}
        db.delete(rec)
    elif target_table == "treatment_notes":
        rec = db.query(TreatmentNote).filter(TreatmentNote.id == target_record_id).first()
        if not rec:
            raise HTTPException(status_code=404, detail="Treatment note not found")
        before = {"id": rec.id, "note_type": rec.note_type, "content": rec.content}
        db.delete(rec)
    else:
        raise HTTPException(status_code=400, detail="Unsupported target table")

    log_audit(
        db,
        admin_user,
        "PERMANENT_DELETE_HISTORY",
        target_table,
        str(target_record_id),
        details=f"Deleted by {admin_user.username}",
        reason=reason,
        before_snapshot=before,
    )


@router.post("/governance/deletions/{req_id}/review")
def review_deletion_request(
    req_id: int,
    body: DeletionReviewRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    req = db.query(DeletionRequest).filter(DeletionRequest.id == req_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Deletion request not found")
    if req.status != "Pending":
        raise HTTPException(status_code=400, detail=f"Request already {req.status}")

    if body.decision == "reject":
        req.status = "Rejected"
        req.reviewed_by = current_user.id
        req.review_notes = body.review_notes
        req.reviewed_at = datetime.now()
        log_audit(db, current_user, "REJECT_DELETION_REQUEST", "deletion_requests", str(req.id), reason=body.review_notes or "Rejected")
        db.commit()
        return {"id": req.id, "status": req.status, "message": "Deletion request rejected."}

    if not body.confirm:
        raise HTTPException(status_code=400, detail="Explicit confirmation popup approval (confirm=true) is required before permanent deletion.")

    _execute_history_delete(db, req.target_table, req.target_record_id, current_user, req.reason)
    req.status = "Approved"
    req.reviewed_by = current_user.id
    req.review_notes = body.review_notes
    req.reviewed_at = datetime.now()
    db.commit()
    return {"id": req.id, "status": req.status, "message": "History record permanently deleted and audited."}


@router.delete("/admin/history/{target_table}/{record_id}")
def admin_direct_delete_history(
    target_table: Literal["patient_history_entries", "treatment_notes"],
    record_id: int,
    reason: str = Query(..., min_length=3),
    confirm: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    if not confirm:
        raise HTTPException(status_code=400, detail="confirm=true is required for permanent deletion")
    _execute_history_delete(db, target_table, record_id, current_user, reason)
    db.commit()
    return {"message": f"Record {record_id} permanently deleted from {target_table}."}


@router.put("/admin/history/{target_table}/{record_id}")
def admin_direct_edit_history(
    target_table: Literal["patient_history_entries", "treatment_notes"],
    record_id: int,
    body: AdminEditHistoryRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    if target_table == "patient_history_entries":
        rec = db.query(PatientHistoryEntry).filter(PatientHistoryEntry.id == record_id).first()
        if not rec:
            raise HTTPException(status_code=404, detail="History record not found")
        before = {"entry_type": rec.entry_type, "summary": rec.summary, "details": rec.details}
        if body.title:
            rec.entry_type = body.title.strip()
        rec.summary = body.summary_or_content.strip()
        if body.details is not None:
            rec.details = body.details.strip()
        after = {"entry_type": rec.entry_type, "summary": rec.summary, "details": rec.details}
    else:
        rec = db.query(TreatmentNote).filter(TreatmentNote.id == record_id).first()
        if not rec:
            raise HTTPException(status_code=404, detail="Treatment note not found")
        before = {"note_type": rec.note_type, "content": rec.content}
        if body.title:
            rec.note_type = body.title.strip()
        rec.content = body.summary_or_content.strip()
        after = {"note_type": rec.note_type, "content": rec.content}

    log_audit(
        db,
        current_user,
        "ADMIN_EDIT_HISTORY",
        target_table,
        str(record_id),
        details=f"History record edited by Admin {current_user.username}",
        reason=body.reason,
        before_snapshot=before,
        after_snapshot=after,
    )
    db.commit()
    return {"message": f"Record {record_id} updated in {target_table}."}


# --- Admin Data Correction ---
@router.post("/governance/corrections")
def submit_data_correction_request(
    body: DataCorrectionCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception", "doctor", "admin")),
):
    req = DataCorrectionRequest(
        hospital_id=current_user.hospital_id,
        target_table=body.target_table,
        target_record_id=body.target_record_id,
        wrong_data=body.wrong_data,
        correct_data=body.correct_data,
        reason=body.reason,
        status="Pending",
        requested_by=current_user.id,
    )
    db.add(req)
    db.flush()
    log_audit(db, current_user, "REQUEST_DATA_CORRECTION", body.target_table, str(body.target_record_id), reason=body.reason)
    db.commit()
    db.refresh(req)
    return {"id": req.id, "status": req.status, "message": "Data correction request submitted."}


@router.get("/governance/corrections")
def list_data_correction_requests(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "reception")),
):
    q = db.query(DataCorrectionRequest)
    if current_user.role == "reception":
        q = q.filter(DataCorrectionRequest.requested_by == current_user.id)
    rows = q.order_by(DataCorrectionRequest.id.desc()).limit(100).all()
    out = []
    for r in rows:
        requester = db.query(User).filter(User.id == r.requested_by).first()
        out.append({
            "id": r.id,
            "target_table": r.target_table,
            "target_record_id": r.target_record_id,
            "wrong_data": r.wrong_data,
            "correct_data": r.correct_data,
            "reason": r.reason,
            "status": r.status,
            "requested_by": requester.full_name if requester else "Staff",
            "review_notes": r.review_notes,
            "created_at": r.created_at.strftime("%Y-%m-%d %H:%M"),
        })
    return out


@router.post("/governance/corrections/{req_id}/resolve")
def resolve_data_correction(
    req_id: int,
    body: DataCorrectionResolve,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    req = db.query(DataCorrectionRequest).filter(DataCorrectionRequest.id == req_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Correction request not found")

    before_snap = None
    after_snap = None
    if body.status in {"Approved", "Corrected"} and body.apply_fields:
        if req.target_table == "patients":
            p = db.query(Patient).filter(Patient.id == req.target_record_id).first()
            if not p:
                raise HTTPException(status_code=404, detail="Target patient not found")
            before_snap = {"full_name": p.full_name, "age": p.age, "cnic": p.cnic, "guardian_name": p.guardian_name}
            _apply_patient_fields(p, body.apply_fields)
            after_snap = {"full_name": p.full_name, "age": p.age, "cnic": p.cnic, "guardian_name": p.guardian_name}
        elif req.target_table == "visits":
            v = db.query(Visit).filter(Visit.id == req.target_record_id).first()
            if not v:
                raise HTTPException(status_code=404, detail="Target visit not found")
            before_snap = {"routed_department": v.routed_department, "assigned_doctor_id": v.assigned_doctor_id, "stage": v.stage}
            _apply_visit_fields(v, body.apply_fields)
            after_snap = {"routed_department": v.routed_department, "assigned_doctor_id": v.assigned_doctor_id, "stage": v.stage}

    req.status = body.status
    req.reviewed_by = current_user.id
    req.review_notes = body.review_notes
    req.reviewed_at = datetime.now()
    log_audit(
        db,
        current_user,
        f"CORRECTION_{body.status.upper()}",
        req.target_table,
        str(req.target_record_id),
        reason=req.reason,
        before_snapshot=before_snap,
        after_snapshot=after_snap,
    )
    db.commit()
    return {"id": req.id, "status": req.status, "message": f"Correction request marked {req.status}."}


@router.put("/admin/records/patients/{patient_id}")
def admin_edit_patient_record(
    patient_id: int,
    body: AdminEditPatientRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    p = db.query(Patient).filter(Patient.id == patient_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Patient not found")
    before = {"full_name": p.full_name, "age": p.age, "cnic": p.cnic, "guardian_name": p.guardian_name}
    _apply_patient_fields(p, body.model_dump(exclude={"reason"}, exclude_unset=True))
    after = {"full_name": p.full_name, "age": p.age, "cnic": p.cnic, "guardian_name": p.guardian_name}
    log_audit(db, current_user, "ADMIN_EDIT_PATIENT", "patients", str(p.id), reason=body.reason, before_snapshot=before, after_snapshot=after)
    db.commit()
    return {"message": "Patient record updated by Admin.", "patient_id": p.id}


@router.put("/admin/records/visits/{visit_id}")
def admin_edit_visit_record(
    visit_id: int,
    body: AdminEditVisitRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    v = db.query(Visit).filter(Visit.id == visit_id).first()
    if not v:
        raise HTTPException(status_code=404, detail="Visit not found")
    before = {
        "routed_department": v.routed_department,
        "assigned_doctor_id": v.assigned_doctor_id,
        "stage": v.stage,
        "patient_status": v.patient_status,
        "chief_complaint": v.chief_complaint,
    }
    _apply_visit_fields(v, body.model_dump(exclude={"reason"}, exclude_unset=True))
    after = {
        "routed_department": v.routed_department,
        "assigned_doctor_id": v.assigned_doctor_id,
        "stage": v.stage,
        "patient_status": v.patient_status,
        "chief_complaint": v.chief_complaint,
    }
    log_audit(db, current_user, "ADMIN_EDIT_VISIT", "visits", str(v.id), reason=body.reason, before_snapshot=before, after_snapshot=after)
    db.commit()
    return {"message": "Visit record updated by Admin.", "visit_id": v.id}


@router.get("/admin/records")
def admin_browse_records(
    q: Optional[str] = None,
    limit: int = 100,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    limit = min(max(int(limit), 1), 300)
    p_query = db.query(Patient)
    if q and q.strip():
        pat = f"%{q.strip()}%"
        p_query = p_query.filter(
            or_(
                Patient.full_name.ilike(pat),
                Patient.mrn.ilike(pat),
                Patient.temp_token.ilike(pat),
                Patient.cnic.ilike(pat),
                Patient.patient_phone.ilike(pat),
            )
        )
    patients = p_query.order_by(Patient.id.desc()).limit(limit).all()
    p_ids = [p.id for p in patients]

    v_query = db.query(Visit)
    if q and q.strip():
        v_query = v_query.filter(Visit.patient_id.in_(p_ids) if p_ids else Visit.id == -1)
    visits = v_query.order_by(Visit.id.desc()).limit(limit).all()

    h_query = db.query(PatientHistoryEntry).filter(PatientHistoryEntry.deleted_at.is_(None))
    t_query = db.query(TreatmentNote)
    if q and q.strip():
        h_query = h_query.filter(PatientHistoryEntry.patient_id.in_(p_ids) if p_ids else PatientHistoryEntry.id == -1)
        v_ids = [v.id for v in visits]
        t_query = t_query.filter(TreatmentNote.visit_id.in_(v_ids) if v_ids else TreatmentNote.id == -1)

    history_rows = [
        {
            "target_table": "patient_history_entries",
            "id": e.id,
            "patient_id": e.patient_id,
            "patient_name": db.query(Patient).filter(Patient.id == e.patient_id).first().full_name if db.query(Patient).filter(Patient.id == e.patient_id).first() else "Unknown",
            "visit_id": e.visit_id,
            "title": e.entry_type,
            "content": e.summary + (f" — {e.details}" if e.details else ""),
            "created_at": e.recorded_at.strftime("%Y-%m-%d %H:%M"),
        }
        for e in h_query.order_by(PatientHistoryEntry.id.desc()).limit(limit).all()
    ]
    note_rows = [
        {
            "target_table": "treatment_notes",
            "id": n.id,
            "patient_id": n.visit.patient_id if n.visit else None,
            "patient_name": n.visit.patient.full_name if (n.visit and n.visit.patient) else "Unknown",
            "visit_id": n.visit_id,
            "title": n.note_type,
            "content": n.content,
            "created_at": n.created_at.strftime("%Y-%m-%d %H:%M"),
        }
        for n in t_query.order_by(TreatmentNote.id.desc()).limit(limit).all()
    ]

    return {
        "patients": [
            {
                "id": p.id,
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
                "guardian_address": p.guardian_address,
                "created_at": p.created_at.strftime("%Y-%m-%d %H:%M") if p.created_at else None,
            }
            for p in patients
        ],
        "visits": [
            {
                "id": v.id,
                "patient_id": v.patient_id,
                "patient_name": v.patient.full_name if v.patient else "Unknown",
                "mrn": v.patient.mrn if v.patient else None,
                "temp_token": v.patient.temp_token if v.patient else None,
                "routed_department": v.routed_department,
                "assigned_doctor_id": v.assigned_doctor_id,
                "doctor_name": v.assigned_doctor.full_name if v.assigned_doctor else None,
                "bed_code": v.assigned_bed.bed_code if v.assigned_bed else None,
                "stage": v.stage,
                "patient_status": v.patient_status,
                "chief_complaint": v.chief_complaint,
                "discharge_summary": v.discharge_summary,
                "admitted_at": v.admitted_at.strftime("%Y-%m-%d %H:%M") if v.admitted_at else None,
            }
            for v in visits
        ],
        "history": sorted(history_rows + note_rows, key=lambda x: x["created_at"], reverse=True),
    }


@router.delete("/admin/records/patients/{patient_id}")
def admin_direct_delete_patient(
    patient_id: int,
    reason: str = Query(..., min_length=3, max_length=1000),
    confirm: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    if not confirm:
        raise HTTPException(status_code=400, detail="confirm=true is required for permanent deletion")
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")

    before = {
        "id": patient.id,
        "mrn": patient.mrn,
        "temp_token": patient.temp_token,
        "full_name": patient.full_name,
        "cnic": patient.cnic,
    }
    _delete_patient_cascade(db, patient)
    log_audit(
        db,
        current_user,
        "PERMANENT_DELETE_PATIENT",
        "patients",
        str(patient_id),
        details=f"Patient #{patient_id} ({before['full_name']}) permanently deleted by Admin {current_user.username}",
        reason=reason,
        before_snapshot=before,
    )
    db.commit()
    return {"message": f"Patient #{patient_id} ({before['full_name']}) and related visit/history records permanently deleted."}


@router.delete("/admin/records/visits/{visit_id}")
def admin_direct_delete_visit(
    visit_id: int,
    reason: str = Query(..., min_length=3, max_length=1000),
    confirm: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    if not confirm:
        raise HTTPException(status_code=400, detail="confirm=true is required for permanent deletion")
    visit = db.query(Visit).filter(Visit.id == visit_id).first()
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")

    before = {
        "id": visit.id,
        "patient_id": visit.patient_id,
        "patient_name": visit.patient.full_name if visit.patient else None,
        "routed_department": visit.routed_department,
        "stage": visit.stage,
        "patient_status": visit.patient_status,
    }
    _delete_visit_cascade(db, visit)
    log_audit(
        db,
        current_user,
        "PERMANENT_DELETE_VISIT",
        "visits",
        str(visit_id),
        details=f"Visit #{visit_id} permanently deleted by Admin {current_user.username}",
        reason=reason,
        before_snapshot=before,
    )
    db.commit()
    return {"message": f"Visit #{visit_id} permanently deleted and bed freed if occupied."}


# --- Appointments ---
@router.get("/appointments")
def list_appointments(
    hospital_id: Optional[int] = None,
    doctor_id: Optional[int] = None,
    status: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "reception", "doctor", "hospital_staff")),
):
    q = db.query(Appointment)
    if hospital_id is not None:
        q = q.filter(Appointment.hospital_id == hospital_id)
    if doctor_id is not None:
        q = q.filter(Appointment.doctor_id == doctor_id)
    if status:
        q = q.filter(Appointment.status == status)
    rows = q.order_by(Appointment.scheduled_at.desc()).limit(100).all()
    return [
        {
            "id": a.id,
            "hospital_id": a.hospital_id,
            "patient_id": a.patient_id,
            "patient_name": a.patient.full_name if a.patient else "Patient",
            "mrn": a.patient.mrn if a.patient else None,
            "doctor_id": a.doctor_id,
            "doctor_name": a.doctor.full_name if a.doctor else "Doctor",
            "scheduled_at": a.scheduled_at.strftime("%Y-%m-%d %H:%M"),
            "reason": a.reason,
            "status": a.status,
        }
        for a in rows
    ]


@router.post("/appointments")
def create_appointment(
    body: AppointmentCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception", "admin")),
):
    if not db.query(Patient).filter(Patient.id == body.patient_id).first():
        raise HTTPException(status_code=404, detail="Patient not found")
    doc = db.query(User).filter(User.id == body.doctor_id, User.role == "doctor").first()
    if not doc:
        raise HTTPException(status_code=404, detail="Doctor not found")
    try:
        dt = datetime.fromisoformat(body.scheduled_at)
    except ValueError:
        raise HTTPException(status_code=422, detail="scheduled_at must be ISO datetime format (YYYY-MM-DDTHH:MM:SS)")

    appt = Appointment(
        hospital_id=body.hospital_id or current_user.hospital_id or doc.hospital_id,
        patient_id=body.patient_id,
        doctor_id=body.doctor_id,
        scheduled_at=dt,
        reason=body.reason,
        status="scheduled",
        created_by=current_user.id,
    )
    db.add(appt)
    db.flush()
    log_audit(db, current_user, "CREATE_APPOINTMENT", "appointments", str(appt.id), f"doctor={doc.username}")
    db.commit()
    db.refresh(appt)
    return {"id": appt.id, "status": appt.status, "scheduled_at": appt.scheduled_at.strftime("%Y-%m-%d %H:%M")}


@router.patch("/appointments/{appointment_id}/status")
def update_appointment_status(
    appointment_id: int,
    body: AppointmentStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception", "doctor", "admin")),
):
    appt = db.query(Appointment).filter(Appointment.id == appointment_id).first()
    if not appt:
        raise HTTPException(status_code=404, detail="Appointment not found")
    appt.status = body.status
    log_audit(db, current_user, "UPDATE_APPOINTMENT_STATUS", "appointments", str(appt.id), body.status)
    db.commit()
    return {"id": appt.id, "status": appt.status}


# --- Sensitive Patient Status Transitions (Critical / Deceased Guard) ---
@router.patch("/visits/{visit_id}/status")
async def update_visit_patient_status(
    visit_id: int,
    body: VisitStatusUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("doctor", "admin")),
):
    visit = db.query(Visit).filter(Visit.id == visit_id).first()
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")

    if body.patient_status in {"Critical", "Deceased"}:
        if not body.confirm:
            raise HTTPException(status_code=400, detail=f"Confirmation required before marking patient {body.patient_status}.")
        if not body.reason or len(body.reason.strip()) < 3:
            raise HTTPException(status_code=422, detail=f"Clinical reason is required when marking patient {body.patient_status}.")

    old_status = visit.patient_status
    visit.patient_status = body.patient_status
    visit.status_reason = body.reason.strip() if body.reason else None
    visit.status_changed_by = current_user.id

    if body.patient_status == "Deceased":
        visit.deceased_at = datetime.now()
        visit.stage = "discharged"
        visit.discharged_at = datetime.now()
        if visit.assigned_bed_id:
            bed = db.query(Bed).filter(Bed.id == visit.assigned_bed_id).first()
            if bed:
                bed.is_occupied = False
    elif body.patient_status == "Discharged":
        visit.stage = "discharged"
        visit.discharged_at = datetime.now()
    elif body.patient_status == "Transferred":
        visit.stage = "transferred"
    elif body.patient_status in {"Admitted", "Under Treatment", "Critical"} and visit.stage != "discharged":
        visit.stage = "admitted"

    log_audit(
        db,
        current_user,
        "UPDATE_PATIENT_STATUS",
        "visits",
        str(visit.id),
        reason=body.reason,
        before_snapshot={"patient_status": old_status},
        after_snapshot={"patient_status": body.patient_status},
    )
    db.commit()
    await manager.broadcast({
        "type": "patient_status_changed",
        "visit_id": visit.id,
        "patient_status": visit.patient_status,
        "message": f"STATUS UPDATE: {visit.patient.full_name} marked {visit.patient_status}",
    })
    return {"visit_id": visit.id, "patient_status": visit.patient_status, "stage": visit.stage}
