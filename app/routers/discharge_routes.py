import io
from datetime import datetime
from typing import Literal, Optional
from xml.sax.saxutils import escape
import qrcode
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Image as RLImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session
from app.auth import log_audit, require_roles
from app.database import get_db
from app.models import (
    Bed,
    Hospital,
    LabReport,
    Medication,
    Patient,
    PatientAllergy,
    PatientHistoryEntry,
    User,
    Visit,
)
from app.routers.lab_transfer_routes import _serialize_full_visit
from app.routers.qr_clinical_routes import ensure_patient_qr
from app.ws import manager

router = APIRouter(prefix="/api/discharge", tags=["Step 7: Recovery, Discharge & PDF"])


class DischargeRequest(BaseModel):
    discharge_summary: Optional[str] = "Patient recovered well and cleared for discharge."


class DischargeHistoryFormRequest(BaseModel):
    visit_id: Optional[int] = None
    entry_type: Literal["History", "Diagnosis", "Procedure", "Note"] = "History"
    summary: str = Field(..., min_length=2, max_length=250)
    details: Optional[str] = None
    chronic_diseases: Optional[str] = None
    allergies_summary: Optional[str] = None


def _build_qr_png_bytes(qr_uid: str) -> io.BytesIO:
    img = qrcode.make(qr_uid)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


def _serialize_discharge_visit(v: Visit, db: Session, user_id: Optional[int] = None) -> dict:
    p = v.patient
    qr = ensure_patient_qr(db, p, created_by=user_id)
    history_rows = (
        db.query(PatientHistoryEntry)
        .filter(PatientHistoryEntry.patient_id == p.id, PatientHistoryEntry.deleted_at.is_(None))
        .order_by(PatientHistoryEntry.id.desc())
        .all()
    )
    data = _serialize_full_visit(v)
    data["discharge_summary"] = v.discharge_summary
    data["discharged_at"] = v.discharged_at.strftime("%Y-%m-%d %H:%M") if v.discharged_at else None
    data["patient_qr_uid"] = qr.qr_uid
    data["qr_image_url"] = f"/api/qr/code/{qr.qr_uid}/image"
    data["chronic_diseases"] = p.chronic_diseases
    data["allergies_summary"] = p.allergies_summary
    data["history_entries"] = [
        {
            "id": h.id,
            "entry_type": h.entry_type,
            "summary": h.summary,
            "details": h.details,
            "recorded_at": h.recorded_at.strftime("%Y-%m-%d %H:%M"),
        }
        for h in history_rows
    ]
    return data


@router.get("/patients")
def list_discharge_and_archived(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception", "doctor", "scan_staff", "lab_staff")),
):
    visits = (
        db.query(Visit)
        .filter(Visit.stage.in_(["admitted", "discharged"]))
        .order_by(Visit.id.desc())
        .all()
    )
    result = [_serialize_discharge_visit(v, db, current_user.id) for v in visits]
    db.commit()
    return result


@router.post("/patients/{patient_id}/history-form")
def submit_discharge_history_form(
    patient_id: int,
    body: DischargeHistoryFormRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception", "doctor", "admin")),
):
    patient = db.query(Patient).filter(Patient.id == patient_id).first()
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")

    if body.chronic_diseases is not None and body.chronic_diseases.strip():
        patient.chronic_diseases = body.chronic_diseases.strip()
    if body.allergies_summary is not None and body.allergies_summary.strip():
        patient.allergies_summary = body.allergies_summary.strip()

    entry = PatientHistoryEntry(
        patient_id=patient.id,
        visit_id=body.visit_id,
        hospital_id=current_user.hospital_id,
        recorded_by=current_user.id,
        entry_type=body.entry_type,
        summary=body.summary.strip(),
        details=body.details.strip() if body.details else None,
    )
    db.add(entry)
    qr = ensure_patient_qr(db, patient, created_by=current_user.id)
    db.flush()
    log_audit(
        db,
        current_user,
        "ADD_DISCHARGE_HISTORY_FORM",
        "patient_history_entries",
        str(entry.id),
        details=f"patient_id={patient.id}, summary={entry.summary}",
        hospital_id=current_user.hospital_id,
    )
    db.commit()
    db.refresh(entry)
    return {
        "id": entry.id,
        "patient_id": patient.id,
        "patient_qr_uid": qr.qr_uid,
        "entry_type": entry.entry_type,
        "summary": entry.summary,
        "details": entry.details,
        "chronic_diseases": patient.chronic_diseases,
        "allergies_summary": patient.allergies_summary,
        "recorded_at": entry.recorded_at.strftime("%Y-%m-%d %H:%M"),
        "message": "Patient history form saved and linked to Patient QR & Discharge PDF.",
    }


@router.post("/visits/{visit_id}/complete")
async def discharge_patient(
    visit_id: int,
    body: DischargeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception", "doctor")),
):
    visit = db.query(Visit).filter(Visit.id == visit_id).first()
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")
    if visit.stage == "discharged":
        raise HTTPException(status_code=400, detail="Patient is already discharged")

    freed_bed = None
    if visit.assigned_bed_id:
        bed = db.query(Bed).filter(Bed.id == visit.assigned_bed_id).first()
        if bed:
            bed.is_occupied = False
            freed_bed = bed.bed_code

    visit.stage = "discharged"
    visit.patient_status = "Discharged"
    visit.discharge_summary = body.discharge_summary or "Patient recovered and discharged."
    visit.discharged_at = datetime.now()
    qr = ensure_patient_qr(db, visit.patient, created_by=current_user.id)
    log_audit(
        db,
        current_user,
        "COMPLETE_DISCHARGE",
        "visit",
        str(visit.id),
        details=f"bed_freed={freed_bed}, qr={qr.qr_uid}",
        hospital_id=visit.hospital_id,
    )
    db.commit()
    db.refresh(visit)

    await manager.broadcast({
        "type": "patient_discharged",
        "visit_id": visit.id,
        "bed_code": freed_bed,
        "patient_qr_uid": qr.qr_uid,
        "message": f"DISCHARGED: {visit.patient.full_name} ({visit.patient.mrn or visit.patient.temp_token}) — Bed {freed_bed or 'N/A'} is now FREE!",
    })

    return _serialize_discharge_visit(visit, db, current_user.id)


def _render_discharge_pdf_bytes(visit: Visit, db: Session, user_id: Optional[int] = None) -> tuple[bytes, str]:
    p = visit.patient
    qr = ensure_patient_qr(db, p, created_by=user_id)
    db.commit()

    hosp = db.query(Hospital).filter(Hospital.id == (visit.hospital_id or p.primary_hospital_id)).first()
    hosp_name = hosp.name if hosp else "TriageIQ Smart Hospital"

    qr_buf = _build_qr_png_bytes(qr.qr_uid)
    qr_image = RLImage(qr_buf, width=78, height=78)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=30, bottomMargin=30, leftMargin=38, rightMargin=38)
    styles = getSampleStyleSheet()
    elements = []

    # Header with Embedded Scannable Patient QR Code
    title_block = Paragraph(
        f"<b>TriageIQ — Treatment, History &amp; Discharge Summary</b><br/>"
        f"<font size='10' color='#0369a1'>{escape(hosp_name)}</font><br/>"
        f"<font size='8' color='#475569'>Scan QR in TriageIQ Cross-Hospital Portal to access full consented clinical history.</font>",
        styles["Normal"],
    )
    qr_cell = [
        qr_image,
        Paragraph(f"<font size='7'><b>QR: {escape(qr.qr_uid)}</b></font>", styles["Normal"]),
    ]
    header_tbl = Table([[title_block, qr_cell]], colWidths=[415, 100])
    header_tbl.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (1, 0), (1, 0), "CENTER"),
        ("BOX", (1, 0), (1, 0), 0.75, colors.HexColor("#0284c7")),
        ("BACKGROUND", (1, 0), (1, 0), colors.HexColor("#f0f9ff")),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))
    elements.append(header_tbl)
    elements.append(Spacer(1, 12))

    # Patient & Admission Table
    patient_id_str = p.mrn or p.temp_token
    info_data = [
        ["Patient ID (MRN):", escape(str(patient_id_str)), "Patient QR UID:", escape(str(qr.qr_uid))],
        ["Patient Name:", escape(str(p.full_name)), "Age / Gender:", f"{p.age or 'N/A'} / {escape(str(p.gender or 'N/A'))}"],
        ["Blood Group:", escape(str(p.blood_group or "Unknown")), "Arrival Mode:", escape(str(p.arrival_mode))],
        ["Guardian:", escape(str(p.guardian_name or "N/A")), "Guardian Phone:", escape(str(p.guardian_phone or "N/A"))],
        ["Department:", escape(str(visit.routed_department or "N/A")), "Assigned Bed:", escape(str(visit.assigned_bed.bed_code if visit.assigned_bed else "N/A"))],
        ["Attending Doctor:", escape(str(visit.assigned_doctor.full_name if visit.assigned_doctor else "N/A")), "Status:", escape(str(visit.patient_status or visit.stage.upper()))],
        ["Admitted At:", visit.admitted_at.strftime("%Y-%m-%d %H:%M"), "Discharged At:", visit.discharged_at.strftime("%Y-%m-%d %H:%M") if visit.discharged_at else "Active"],
        ["Allergies Summary:", escape(str(p.allergies_summary or "None recorded")), "Chronic Conditions:", escape(str(p.chronic_diseases or "None recorded"))],
    ]
    t = Table(info_data, colWidths=[105, 152, 105, 152])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f1f5f9")),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#f1f5f9")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("PADDING", (0, 0), (-1, -1), 5),
    ]))
    elements.append(t)
    elements.append(Spacer(1, 12))

    # 1. AI Triage & Vitals
    elements.append(Paragraph("<b>1. Scan Room AI Assessment &amp; Vitals</b>", styles["Heading3"]))
    elements.append(Paragraph(
        f"<b>Chief Complaint:</b> {escape(str(visit.chief_complaint or 'N/A'))} | "
        f"<b>AI Verdict:</b> {escape(str(visit.ai_severity or 'N/A'))} ({visit.ai_confidence or '--'}%)",
        styles["Normal"],
    ))
    if visit.vitals:
        v = visit.vitals[-1]
        elements.append(Paragraph(
            f"Heart Rate: {v.heart_rate} bpm | BP: {v.systolic_bp}/{v.diastolic_bp} mmHg | "
            f"SpO2: {v.spo2}% | Temp: {v.temperature} F | Consciousness: {escape(v.consciousness)}<br/>"
            f"Scan Note: {escape(str(v.scan_image_note or 'None'))}",
            styles["Normal"],
        ))
    elements.append(Spacer(1, 10))

    # 2. Support Services & Formal Lab Reports
    elements.append(Paragraph("<b>2. Lab, Blood Bank &amp; Pharmacy Reports</b>", styles["Heading3"]))
    lab_rows = db.query(LabReport).filter(LabReport.patient_id == p.id).order_by(LabReport.id.desc()).all()
    if not visit.support_requests and not lab_rows:
        elements.append(Paragraph("No lab or support requests recorded.", styles["Normal"]))
    else:
        for sr in visit.support_requests:
            crit = " [CRITICAL]" if sr.critical_finding else ""
            elements.append(Paragraph(
                f"• <b>{escape(sr.service_type)}</b> ({escape(sr.details)}): {escape(str(sr.result_notes or sr.status))}{crit}",
                styles["Normal"],
            ))
        for lr in lab_rows:
            crit = " [CRITICAL]" if lr.is_critical else ""
            elements.append(Paragraph(
                f"• [{lr.reported_at.strftime('%Y-%m-%d')}] <b>{escape(lr.test_name)}</b>: {escape(lr.result_summary)}{crit}",
                styles["Normal"],
            ))
    elements.append(Spacer(1, 10))

    # 3. Doctor Treatment Notes & Active Medications
    elements.append(Paragraph("<b>3. Doctor Treatment Notes &amp; Medications</b>", styles["Heading3"]))
    med_rows = db.query(Medication).filter(Medication.patient_id == p.id).order_by(Medication.id.desc()).all()
    if not visit.treatment_notes and not med_rows:
        elements.append(Paragraph("No treatment notes or medications recorded.", styles["Normal"]))
    else:
        for tn in visit.treatment_notes:
            doc_name = tn.doctor.full_name if tn.doctor else "Doctor"
            elements.append(Paragraph(
                f"• [{tn.created_at.strftime('%Y-%m-%d %H:%M')}] <b>{escape(tn.note_type)}</b> "
                f"({escape(doc_name)}): {escape(tn.content)}",
                styles["Normal"],
            ))
        for m in med_rows:
            risk = " [HIGH RISK]" if m.is_high_risk else ""
            elements.append(Paragraph(
                f"• <b>Rx {escape(m.drug_name)}</b> {escape(m.dosage)} — {escape(m.frequency)} ({m.duration_days} days){risk}",
                styles["Normal"],
            ))
    elements.append(Spacer(1, 10))

    # 4. Patient Medical History & Allergies
    elements.append(Paragraph("<b>4. Patient Medical History &amp; Recorded Allergies</b>", styles["Heading3"]))
    hist_rows = (
        db.query(PatientHistoryEntry)
        .filter(PatientHistoryEntry.patient_id == p.id, PatientHistoryEntry.deleted_at.is_(None))
        .order_by(PatientHistoryEntry.id.desc())
        .all()
    )
    allergy_rows = db.query(PatientAllergy).filter(PatientAllergy.patient_id == p.id).all()
    if allergy_rows:
        al_str = ", ".join(f"{escape(a.allergen)} ({escape(a.severity)})" for a in allergy_rows)
        elements.append(Paragraph(f"<b>Recorded Allergies:</b> {al_str}", styles["Normal"]))
    if not hist_rows:
        elements.append(Paragraph("No additional medical history form entries recorded.", styles["Normal"]))
    else:
        for h in hist_rows:
            det = f" — {escape(h.details)}" if h.details else ""
            elements.append(Paragraph(
                f"• [{h.recorded_at.strftime('%Y-%m-%d %H:%M')}] <b>{escape(h.entry_type)}</b>: {escape(h.summary)}{det}",
                styles["Normal"],
            ))
    elements.append(Spacer(1, 10))

    # 5. Discharge Summary
    elements.append(Paragraph("<b>5. Discharge Summary &amp; Instructions</b>", styles["Heading3"]))
    elements.append(Paragraph(escape(str(visit.discharge_summary or "Pending final discharge.")), styles["Normal"]))
    elements.append(Spacer(1, 18))
    elements.append(Paragraph("<i>Generated by TriageIQ Smart Hospital System — Verified with Patient QR Identity</i>", styles["Normal"]))

    doc.build(elements)
    return buf.getvalue(), str(patient_id_str)


@router.get("/visits/{visit_id}/pdf")
def generate_discharge_pdf(
    visit_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("reception", "doctor")),
):
    visit = db.query(Visit).filter(Visit.id == visit_id).first()
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")

    pdf_bytes, patient_id_str = _render_discharge_pdf_bytes(visit, db, current_user.id)
    filename = f"TriageIQ_Discharge_{patient_id_str}.pdf"
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )
