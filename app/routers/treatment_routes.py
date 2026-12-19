from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from app.auth import log_audit, require_roles
from app.database import get_db
from app.models import Patient, TreatmentNote, User, Visit
from app.routers.lab_transfer_routes import _serialize_full_visit
from app.ws import manager

router = APIRouter(prefix="/api", tags=["Step 6: Doctor Treatment & Bedside Monitor"])


class AddTreatmentNoteRequest(BaseModel):
    note_type: str = "Progress"  # Diagnosis, Medication, Procedure, Progress
    content: str = Field(..., min_length=1, max_length=4000)


@router.get("/treatment/admitted")
def list_admitted_patients(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("doctor", "reception", "scan_staff", "lab_staff")),
):
    visits = (
        db.query(Visit)
        .filter(Visit.stage == "admitted")
        .order_by(Visit.id.desc())
        .all()
    )
    return [_serialize_full_visit(v) for v in visits]


@router.get("/treatment/lookup/{identifier}")
def lookup_patient_by_id(
    identifier: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("doctor", "reception", "scan_staff", "lab_staff")),
):
    code = identifier.strip().upper()
    patient = (
        db.query(Patient)
        .filter((Patient.mrn == code) | (Patient.temp_token == code))
        .first()
    )
    if not patient:
        raise HTTPException(status_code=404, detail=f"No patient found with ID '{code}'")

    visit = (
        db.query(Visit)
        .filter(Visit.patient_id == patient.id)
        .order_by(Visit.id.desc())
        .first()
    )
    if not visit:
        raise HTTPException(status_code=404, detail="No visit record found for this patient")

    return _serialize_full_visit(visit)


@router.post("/treatment/visits/{visit_id}/notes")
async def add_treatment_note(
    visit_id: int,
    body: AddTreatmentNoteRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("doctor")),
):
    if body.note_type not in {"Diagnosis", "Medication", "Procedure", "Progress"}:
        raise HTTPException(status_code=400, detail="Invalid note_type")

    visit = db.query(Visit).filter(Visit.id == visit_id).first()
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")
    if visit.stage == "discharged":
        raise HTTPException(status_code=400, detail="Visit is already discharged. Record is read-only.")

    note = TreatmentNote(
        visit_id=visit.id,
        doctor_id=current_user.id,
        note_type=body.note_type,
        content=body.content.strip(),
    )
    db.add(note)
    log_audit(db, current_user, "ADD_TREATMENT_NOTE", "visit", str(visit.id), body.note_type)
    db.commit()
    db.refresh(visit)

    await manager.broadcast({
        "type": "treatment_updated",
        "visit_id": visit.id,
        "mrn": visit.patient.mrn,
        "message": f"Doctor {current_user.full_name} added a {body.note_type} update for {visit.patient.mrn or visit.patient.temp_token}",
    })

    return _serialize_full_visit(visit)


# --- Read-Only Bedside Monitor Endpoints (Authenticated Kiosk / Staff) ---
@router.get("/monitor/active-beds")
def list_active_bedside_monitors(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("kiosk", "doctor", "reception", "scan_staff", "lab_staff")),
):
    visits = (
        db.query(Visit)
        .filter(Visit.stage == "admitted")
        .order_by(Visit.id.desc())
        .all()
    )
    return [_serialize_full_visit(v) for v in visits]


@router.get("/monitor/visit/{visit_id}")
def get_bedside_monitor_data(
    visit_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("kiosk", "doctor", "reception", "scan_staff", "lab_staff")),
):
    visit = db.query(Visit).filter(Visit.id == visit_id).first()
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")
    return _serialize_full_visit(visit)
