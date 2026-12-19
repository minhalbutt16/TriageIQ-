import asyncio
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import update
from sqlalchemy.orm import Session
from app.auth import log_audit, require_roles
from app.database import SessionLocal, get_db
from app.models import Bed, DoctorAlert, User, Visit
from app.ws import manager

router = APIRouter(prefix="/api/alerts", tags=["Step 5: Smart Alerts & Bed Allotment"])


class AlertResponseRequest(BaseModel):
    action: str  # accept or decline


async def _create_and_broadcast_alert(db: Session, visit: Visit, doctor: User, is_backup: bool, reason: str):
    alert = DoctorAlert(
        visit_id=visit.id,
        doctor_id=doctor.id,
        is_backup_alert=is_backup,
        status="pending",
    )
    db.add(alert)
    db.commit()
    db.refresh(alert)

    await manager.broadcast({
        "type": "doctor_alert",
        "alert_id": alert.id,
        "visit_id": visit.id,
        "doctor_id": doctor.id,
        "doctor_name": doctor.full_name,
        "department": visit.routed_department,
        "patient_name": visit.patient.full_name,
        "temp_token": visit.patient.temp_token,
        "ai_severity": visit.ai_severity or "Assessed",
        "is_backup_alert": is_backup,
        "message": f"{'BACKUP ' if is_backup else ''}ALERT to {doctor.full_name} ({visit.routed_department}): {visit.patient.full_name} — {reason}",
    })
    return alert


async def _broadcast_critical_unassigned(visit: Visit, reason: str):
    await manager.broadcast({
        "type": "critical_unassigned",
        "visit_id": visit.id,
        "department": visit.routed_department,
        "patient_name": visit.patient.full_name,
        "temp_token": visit.patient.temp_token,
        "message": f"ADMIN ESCALATION: No doctor assigned for {visit.patient.full_name} ({visit.routed_department}) — {reason}",
    })


async def _auto_escalate_if_no_response(alert_id: int, visit_id: int, dept: str, delay_seconds: int = 15):
    await asyncio.sleep(delay_seconds)
    db = SessionLocal()
    try:
        alert = db.query(DoctorAlert).filter(DoctorAlert.id == alert_id).first()
        visit = db.query(Visit).filter(Visit.id == visit_id).first()
        if not alert or not visit:
            return
        if alert.status != "pending" or visit.assigned_doctor_id is not None:
            return

        alert.status = "timed_out"
        alert.responded_at = datetime.now()
        db.commit()

        backup_doc = (
            db.query(User)
            .filter(User.role == "doctor", User.department == dept, User.is_backup == True)  # noqa: E712
            .first()
        )
        if backup_doc and backup_doc.status == "available":
            await _create_and_broadcast_alert(
                db,
                visit,
                backup_doc,
                is_backup=True,
                reason="Primary doctor did not respond within 15s (Auto-Escalated)",
            )
        else:
            await _broadcast_critical_unassigned(
                visit,
                "Primary timed out and Backup doctor is unavailable",
            )
    finally:
        db.close()


@router.post("/visits/{visit_id}/dispatch")
async def dispatch_doctor_alert(
    visit_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception", "scan_staff", "lab_staff", "doctor")),
):
    visit = db.query(Visit).filter(Visit.id == visit_id).first()
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")
    if visit.assigned_doctor_id is not None:
        raise HTTPException(status_code=400, detail="Doctor & Bed already assigned to this visit")

    dept = visit.routed_department or "OPD"
    visit.routed_department = dept

    primary_doc = (
        db.query(User)
        .filter(User.role == "doctor", User.department == dept, User.is_backup == False)  # noqa: E712
        .first()
    )
    backup_doc = (
        db.query(User)
        .filter(User.role == "doctor", User.department == dept, User.is_backup == True)  # noqa: E712
        .first()
    )

    if primary_doc and primary_doc.status == "available":
        alert = await _create_and_broadcast_alert(
            db,
            visit,
            primary_doc,
            is_backup=False,
            reason=f"Severity: {visit.ai_severity or 'Assessed'} (15s response timer active)",
        )
        log_audit(db, current_user, "DISPATCH_ALERT", "visit", str(visit.id), f"Primary: {primary_doc.username}")
        db.commit()
        asyncio.create_task(_auto_escalate_if_no_response(alert.id, visit.id, dept, delay_seconds=15))
        return {
            "message": f"Primary doctor {primary_doc.full_name} alerted (auto-escalates to backup in 15s if unanswered).",
            "alerted_doctor": primary_doc.full_name,
            "is_backup": False,
        }

    # Primary doctor unavailable -> alert Backup if available
    if backup_doc and backup_doc.status == "available":
        reason = f"Primary doctor unavailable ({primary_doc.status if primary_doc else 'N/A'}) — Immediate Backup Alert"
        await _create_and_broadcast_alert(db, visit, backup_doc, is_backup=True, reason=reason)
        log_audit(db, current_user, "DISPATCH_ALERT", "visit", str(visit.id), f"Backup: {backup_doc.username}")
        db.commit()
        return {
            "message": f"Primary doctor unavailable! Backup doctor {backup_doc.full_name} alerted immediately.",
            "alerted_doctor": backup_doc.full_name,
            "is_backup": True,
        }

    # Neither primary nor backup is available -> escalate to Hospital Admin
    if backup_doc:
        reason = f"Primary ({primary_doc.status if primary_doc else 'N/A'}) & Backup ({backup_doc.status}) unavailable — Admin Escalation Triggered"
        await _create_and_broadcast_alert(db, visit, backup_doc, is_backup=True, reason=reason)
        await _broadcast_critical_unassigned(visit, reason)
        return {
            "message": f"Both primary and backup doctors unavailable — escalated to Admin & sent urgent backup page to {backup_doc.full_name}.",
            "alerted_doctor": backup_doc.full_name,
            "is_backup": True,
            "admin_escalated": True,
        }

    await _broadcast_critical_unassigned(visit, f"No doctors configured for {dept}")
    raise HTTPException(status_code=404, detail=f"No doctors found for department {dept}")


@router.get("/inbox")
def get_doctor_alerts_inbox(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("doctor", "reception", "scan_staff", "lab_staff")),
):
    query = db.query(DoctorAlert)
    if current_user.role == "doctor":
        query = query.filter(DoctorAlert.doctor_id == current_user.id)

    alerts = query.order_by(DoctorAlert.id.desc()).limit(30).all()
    return [
        {
            "alert_id": a.id,
            "visit_id": a.visit_id,
            "doctor_id": a.doctor_id,
            "doctor_name": a.doctor.full_name,
            "doctor_department": a.doctor.department,
            "is_backup_alert": a.is_backup_alert,
            "status": a.status,
            "patient_name": a.visit.patient.full_name,
            "temp_token": a.visit.patient.temp_token,
            "mrn": a.visit.patient.mrn,
            "ai_severity": a.visit.ai_severity,
            "routed_department": a.visit.routed_department,
            "bed_code": a.visit.assigned_bed.bed_code if a.visit.assigned_bed else None,
            "bed_warning": a.visit.bed_warning,
            "created_at": a.created_at.strftime("%H:%M:%S"),
        }
        for a in alerts
    ]


@router.post("/{alert_id}/respond")
async def respond_to_alert(
    alert_id: int,
    body: AlertResponseRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("doctor")),
):
    alert = db.query(DoctorAlert).filter(DoctorAlert.id == alert_id).first()
    if not alert:
        raise HTTPException(status_code=404, detail="Alert not found")
    if current_user.role != "admin" and alert.doctor_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only respond to alerts assigned to you.",
        )
    if alert.status != "pending":
        raise HTTPException(status_code=400, detail=f"Alert is already '{alert.status}'")

    visit = alert.visit
    if body.action == "decline":
        alert.status = "declined"
        alert.responded_at = datetime.now()
        log_audit(db, current_user, "DECLINE_ALERT", "alert", str(alert.id), f"visit_id={visit.id}")
        db.commit()

        if not alert.is_backup_alert:
            backup_doc = (
                db.query(User)
                .filter(
                    User.role == "doctor",
                    User.department == visit.routed_department,
                    User.is_backup == True,  # noqa: E712
                )
                .first()
            )
            if backup_doc:
                await _create_and_broadcast_alert(
                    db,
                    visit,
                    backup_doc,
                    is_backup=True,
                    reason=f"{alert.doctor.full_name} declined — Backup Doctor Alerted",
                )
                return {"message": "Alert declined and escalated to Backup Doctor."}

        await _broadcast_critical_unassigned(visit, f"{alert.doctor.full_name} declined backup alert")
        return {"message": "Alert declined; Admin escalated because no further backup is available."}

    if body.action != "accept":
        raise HTTPException(status_code=400, detail="Action must be 'accept' or 'decline'")

    # Atomic conditional assignment prevents double-acceptance / timeout race conditions
    res = db.execute(
        update(Visit)
        .where(Visit.id == visit.id, Visit.assigned_doctor_id.is_(None))
        .values(assigned_doctor_id=alert.doctor_id, stage="admitted")
    )
    if res.rowcount == 0:
        db.rollback()
        raise HTTPException(status_code=400, detail="Patient already assigned to another doctor")

    alert.status = "accepted"
    alert.responded_at = datetime.now()

    patient = visit.patient
    if not patient.mrn:
        patient.mrn = f"TIQ-2026-{patient.id:04d}"

    dept = visit.routed_department or "OPD"
    bed_q = db.query(Bed).filter(Bed.department == dept, Bed.is_occupied == False)  # noqa: E712
    if visit.hospital_id is not None:
        bed = bed_q.filter(Bed.hospital_id == visit.hospital_id).first()
    else:
        bed = bed_q.first()

    bed_warning = None
    if not bed:
        if visit.hospital_id is not None:
            bed = db.query(Bed).filter(Bed.hospital_id == visit.hospital_id, Bed.is_occupied == False).first()  # noqa: E712
        else:
            bed = db.query(Bed).filter(Bed.is_occupied == False).first()  # noqa: E712
        if bed:
            bed_warning = f"OVERFLOW: {dept} full — temporarily assigned {bed.bed_code} ({bed.department})"
        else:
            bed_warning = f"WAITLIST: All hospital beds occupied (needs {dept} bed)"

    if bed:
        bed.is_occupied = True
        visit.assigned_bed_id = bed.id
    visit.bed_warning = bed_warning
    visit.patient_status = "Critical" if visit.ai_severity == "Serious" else "Admitted"

    log_audit(
        db,
        current_user,
        "ACCEPT_ALERT",
        "visit",
        str(visit.id),
        f"MRN={patient.mrn}, bed={bed.bed_code if bed else 'WAITLIST'}",
    )
    db.commit()
    db.refresh(visit)

    await manager.broadcast({
        "type": "patient_admitted",
        "visit_id": visit.id,
        "mrn": patient.mrn,
        "bed_code": bed.bed_code if bed else "Waitlist",
        "bed_warning": bed_warning,
        "doctor_name": alert.doctor.full_name,
        "message": f"ADMITTED: {patient.full_name} | ID: {patient.mrn} | Bed: {bed.bed_code if bed else 'WAITLIST'} | Doctor: {alert.doctor.full_name}"
        + (f" [{bed_warning}]" if bed_warning else ""),
    })

    return {
        "message": "Alert accepted! Patient ID generated and Bed allotted." if bed else "Alert accepted! Patient placed on Bed Waitlist.",
        "mrn": patient.mrn,
        "bed_code": bed.bed_code if bed else None,
        "bed_warning": bed_warning,
        "doctor_name": alert.doctor.full_name,
    }
