from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from app.auth import require_roles
from app.database import get_db
from app.models import SupportRequest, User, Visit
from app.ws import manager
from ml.predictor import predict_department

router = APIRouter(prefix="/api", tags=["Steps 3 & 4: Lab & AI Transfer"])


class CompleteSupportRequest(BaseModel):
    result_notes: str
    critical_finding: bool = False


def _run_ai_routing_for_visit(visit: Visit) -> dict:
    latest_vital = visit.vitals[-1] if visit.vitals else None
    any_critical_lab = any(sr.critical_finding for sr in visit.support_requests)

    ai_route = predict_department(
        age=visit.patient.age or 35,
        heart_rate=latest_vital.heart_rate if latest_vital else 80,
        systolic_bp=latest_vital.systolic_bp if latest_vital else 120,
        diastolic_bp=latest_vital.diastolic_bp if latest_vital else 80,
        spo2=latest_vital.spo2 if latest_vital else 98,
        temperature=latest_vital.temperature if latest_vital else 98.6,
        pain_score=latest_vital.pain_score if latest_vital else 1,
        consciousness=latest_vital.consciousness if latest_vital else "Alert",
        trauma_or_surgery_needed=latest_vital.trauma_or_surgery_needed if latest_vital else False,
        critical_lab_finding=any_critical_lab,
    )
    visit.routed_department = ai_route["department"]
    visit.stage = "transferred"
    visit.patient_status = "Transferred"
    return ai_route


def _serialize_full_visit(v: Visit) -> dict:
    p = v.patient
    latest_vital = v.vitals[-1] if v.vitals else None
    return {
        "visit_id": v.id,
        "patient_id": p.id,
        "temp_token": p.temp_token,
        "mrn": p.mrn,
        "full_name": p.full_name,
        "age": p.age,
        "gender": p.gender,
        "blood_group": p.blood_group,
        "arrival_mode": p.arrival_mode,
        "is_urgent_bypass": p.is_urgent_bypass,
        "guardian_name": p.guardian_name,
        "guardian_phone": p.guardian_phone,
        "guardian_address": p.guardian_address,
        "chief_complaint": v.chief_complaint,
        "stage": v.stage,
        "patient_status": v.patient_status,
        "status_reason": v.status_reason,
        "deceased_at": v.deceased_at.strftime("%Y-%m-%d %H:%M") if v.deceased_at else None,
        "ai_severity": v.ai_severity,
        "ai_confidence": v.ai_confidence,
        "routed_department": v.routed_department,
        "bed_code": v.assigned_bed.bed_code if v.assigned_bed else None,
        "bed_warning": v.bed_warning,
        "doctor_name": v.assigned_doctor.full_name if v.assigned_doctor else None,
        "admitted_at": v.admitted_at.strftime("%Y-%m-%d %H:%M"),
        "latest_vitals": {
            "heart_rate": latest_vital.heart_rate,
            "systolic_bp": latest_vital.systolic_bp,
            "diastolic_bp": latest_vital.diastolic_bp,
            "spo2": latest_vital.spo2,
            "temperature": latest_vital.temperature,
            "pain_score": latest_vital.pain_score,
            "consciousness": latest_vital.consciousness,
            "trauma_or_surgery_needed": latest_vital.trauma_or_surgery_needed,
            "scan_image_note": latest_vital.scan_image_note,
            "scan_image_path": latest_vital.scan_image_path,
        } if latest_vital else None,
        "support_requests": [
            {
                "id": sr.id,
                "service_type": sr.service_type,
                "details": sr.details,
                "status": sr.status,
                "result_notes": sr.result_notes,
                "critical_finding": sr.critical_finding,
            }
            for sr in v.support_requests
        ],
        "treatment_notes": [
            {
                "id": tn.id,
                "note_type": tn.note_type,
                "content": tn.content,
                "doctor_name": tn.doctor.full_name if tn.doctor else "Doctor",
                "created_at": tn.created_at.strftime("%Y-%m-%d %H:%M"),
            }
            for tn in v.treatment_notes
        ],
    }


@router.get("/lab/requests")
def list_support_requests(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("lab_staff", "scan_staff", "doctor")),
):
    requests = (
        db.query(SupportRequest)
        .order_by(SupportRequest.status.desc(), SupportRequest.id.desc())
        .all()
    )
    return [
        {
            "id": sr.id,
            "visit_id": sr.visit_id,
            "temp_token": sr.visit.patient.temp_token,
            "patient_name": sr.visit.patient.full_name,
            "ai_severity": sr.visit.ai_severity,
            "visit_stage": sr.visit.stage,
            "routed_department": sr.visit.routed_department,
            "service_type": sr.service_type,
            "details": sr.details,
            "status": sr.status,
            "result_notes": sr.result_notes,
            "critical_finding": sr.critical_finding,
            "requested_at": sr.requested_at.strftime("%Y-%m-%d %H:%M"),
        }
        for sr in requests
    ]


@router.post("/lab/requests/{request_id}/complete")
async def complete_support_request(
    request_id: int,
    body: CompleteSupportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("lab_staff")),
):
    sr = db.query(SupportRequest).filter(SupportRequest.id == request_id).first()
    if not sr:
        raise HTTPException(status_code=404, detail="Support request not found")

    sr.status = "completed"
    sr.result_notes = body.result_notes
    sr.critical_finding = body.critical_finding
    sr.completed_at = datetime.now()
    db.flush()

    visit = sr.visit
    pending_diagnostic = [
        item for item in visit.support_requests
        if item.service_type in {"Lab", "Blood Bank"} and item.status == "pending"
    ]

    ai_route = None
    if len(pending_diagnostic) == 0:
        ai_route = _run_ai_routing_for_visit(visit)
        await manager.broadcast({
            "type": "patient_transferred",
            "visit_id": visit.id,
            "department": ai_route["department"],
            "message": f"REPORT READY -> AI transferred {visit.patient.full_name} ({visit.patient.temp_token}) to {ai_route['department']}!",
        })

    db.commit()
    return {
        "message": "Support request completed",
        "auto_routed": ai_route is not None,
        "routing_result": ai_route,
        "routed_department": visit.routed_department,
        "visit_stage": visit.stage,
    }


@router.post("/transfer/visits/{visit_id}/route")
async def route_patient_to_department(
    visit_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("scan_staff", "lab_staff", "reception", "doctor")),
):
    visit = db.query(Visit).filter(Visit.id == visit_id).first()
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")

    ai_route = _run_ai_routing_for_visit(visit)
    db.commit()
    db.refresh(visit)

    await manager.broadcast({
        "type": "patient_transferred",
        "visit_id": visit.id,
        "department": ai_route["department"],
        "message": f"AI transferred {visit.patient.full_name} ({visit.patient.temp_token}) to {ai_route['department']}!",
    })

    return {
        "routing_result": ai_route,
        "visit": _serialize_full_visit(visit),
    }


@router.get("/transfer/departments")
def get_department_queues(
    department: str = "ALL",
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception", "scan_staff", "lab_staff", "doctor")),
):
    target_stages = ["report_ready", "transferred", "admitted"]
    query = db.query(Visit).filter(Visit.stage.in_(target_stages))
    if department in {"OPD", "OT", "ICU"}:
        query = query.filter(Visit.routed_department == department)

    visits = query.order_by(Visit.id.desc()).all()
    return [_serialize_full_visit(v) for v in visits]