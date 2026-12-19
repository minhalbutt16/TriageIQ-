from datetime import date, datetime, timedelta
from typing import Optional
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.auth import require_roles
from app.database import get_db
from app.models import (
    Appointment,
    Bed,
    DataCorrectionRequest,
    DeletionRequest,
    Hospital,
    Patient,
    User,
    Visit,
)

router = APIRouter(prefix="/api/stats", tags=["Module 4: Hospital Statistics Dashboard"])


@router.get("/dashboard")
def get_hospital_statistics(
    hospital_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "doctor", "reception", "hospital_staff")),
):
    target_hosp_id = hospital_id
    if current_user.role != "admin" and current_user.hospital_id:
        target_hosp_id = current_user.hospital_id

    patient_q = db.query(Patient)
    visit_q = db.query(Visit)
    bed_q = db.query(Bed)
    doc_q = db.query(User).filter(User.role == "doctor", User.is_active == True)  # noqa: E712
    appt_q = db.query(Appointment)

    if target_hosp_id is not None:
        patient_q = patient_q.filter((Patient.primary_hospital_id == target_hosp_id) | (Patient.primary_hospital_id.is_(None)))
        visit_q = visit_q.filter((Visit.hospital_id == target_hosp_id) | (Visit.hospital_id.is_(None)))
        bed_q = bed_q.filter((Bed.hospital_id == target_hosp_id) | (Bed.hospital_id.is_(None)))
        doc_q = doc_q.filter((User.hospital_id == target_hosp_id) | (User.hospital_id.is_(None)))
        appt_q = appt_q.filter((Appointment.hospital_id == target_hosp_id) | (Appointment.hospital_id.is_(None)))

    visits = visit_q.all()
    beds = bed_q.all()
    doctors = doc_q.all()
    appts = appt_q.all()
    today = date.today()

    total_registered = patient_q.count()
    total_admitted = sum(
        1 for v in visits if v.stage in {"admitted", "discharged"} or v.patient_status in {"Admitted", "Under Treatment", "Critical", "Discharged", "Deceased"}
    )
    total_discharged = sum(1 for v in visits if v.patient_status == "Discharged" or (v.stage == "discharged" and v.patient_status != "Deceased"))
    currently_admitted = sum(
        1 for v in visits if v.stage == "admitted" or (v.patient_status in {"Admitted", "Under Treatment", "Critical"} and v.stage != "discharged")
    )
    critical_patients = sum(
        1 for v in visits if v.patient_status == "Critical" or (v.stage != "discharged" and v.ai_severity == "Serious")
    )
    deceased_patients = sum(1 for v in visits if v.patient_status == "Deceased")

    total_doctors = len(doctors)
    available_doctors = sum(1 for d in doctors if d.status == "available")
    appointments_today = sum(1 for a in appts if a.scheduled_at and a.scheduled_at.date() == today and a.status != "cancelled")
    beds_total = len(beds)
    beds_occupied = sum(1 for b in beds if b.is_occupied)
    beds_available = beds_total - beds_occupied

    # Charts: 7-day admissions/discharges & critical trend
    daily_series = []
    critical_series = []
    for offset in range(6, -1, -1):
        d = today - timedelta(days=offset)
        label = d.strftime("%b %d")
        adm_cnt = sum(1 for v in visits if v.admitted_at and v.admitted_at.date() == d)
        dis_cnt = sum(1 for v in visits if v.discharged_at and v.discharged_at.date() == d)
        crit_cnt = sum(1 for v in visits if v.admitted_at and v.admitted_at.date() == d and (v.patient_status == "Critical" or v.ai_severity == "Serious"))
        daily_series.append({"date": label, "admissions": adm_cnt, "discharges": dis_cnt})
        critical_series.append({"date": label, "critical": crit_cnt})

    status_counts = {
        "Admitted": 0,
        "Under Treatment": 0,
        "Critical": 0,
        "Discharged": 0,
        "Deceased": 0,
        "Transferred": 0,
    }
    for v in visits:
        st = v.patient_status
        if st in status_counts:
            status_counts[st] += 1
        elif v.stage == "discharged":
            status_counts["Discharged"] += 1
        elif v.stage == "transferred":
            status_counts["Transferred"] += 1
        elif v.stage == "admitted":
            status_counts["Admitted"] += 1

    dept_counts = {"OPD": 0, "OT": 0, "ICU": 0}
    for v in visits:
        if v.routed_department in dept_counts:
            dept_counts[v.routed_department] += 1

    doc_map = {d.id: d.full_name for d in doctors}
    doctor_counts = []
    for doc_id, doc_name in doc_map.items():
        cnt = sum(1 for v in visits if v.assigned_doctor_id == doc_id)
        doctor_counts.append({"doctor_name": doc_name, "patients": cnt})

    month_start = datetime(today.year, today.month, 1)
    month_visits = [v for v in visits if v.admitted_at and v.admitted_at >= month_start]
    pending_deletions = db.query(DeletionRequest).filter(DeletionRequest.status == "Pending").count()
    pending_corrections = db.query(DataCorrectionRequest).filter(DataCorrectionRequest.status == "Pending").count()
    hosp_q = db.query(Hospital).filter(Hospital.status == "active")
    if target_hosp_id is not None:
        hosp_q = hosp_q.filter(Hospital.id == target_hosp_id)
    active_hosp_list = hosp_q.all()
    total_hospitals = len(active_hosp_list)
    ventilators_total = sum(h.ventilators_count or 0 for h in active_hosp_list)
    ambulances_total = sum(h.ambulances_count or 0 for h in active_hosp_list)
    scan_rooms_total = sum(h.scan_rooms_count or 0 for h in active_hosp_list)
    pharmacy_units_total = sum(h.pharmacy_units_count or 0 for h in active_hosp_list)
    blood_bank_units_total = sum(h.blood_bank_units_count or 0 for h in active_hosp_list)

    return {
        "kpis": {
            "total_registered_patients": total_registered,
            "total_admitted_patients": total_admitted,
            "total_discharged_patients": total_discharged,
            "currently_admitted_patients": currently_admitted,
            "critical_patients": critical_patients,
            "deceased_patients": deceased_patients,
            "total_doctors": total_doctors,
            "available_doctors": available_doctors,
            "appointments_today": appointments_today,
            "beds_available": beds_available,
            "beds_occupied": beds_occupied,
            "beds_total": beds_total,
            "ventilators_total": ventilators_total,
            "ambulances_total": ambulances_total,
            "scan_rooms_total": scan_rooms_total,
            "pharmacy_units_total": pharmacy_units_total,
            "blood_bank_units_total": blood_bank_units_total,
            "pending_deletions": pending_deletions,
            "pending_corrections": pending_corrections,
            "active_hospitals": total_hospitals,
        },
        "charts": {
            "daily_admissions_discharges": daily_series,
            "critical_trend": critical_series,
            "status_breakdown": status_counts,
            "department_counts": dept_counts,
            "doctor_counts": doctor_counts,
            "monthly_summary": {
                "month": today.strftime("%B %Y"),
                "monthly_visits": len(month_visits),
                "monthly_discharges": sum(1 for v in month_visits if v.stage == "discharged"),
                "bed_utilization_pct": round((beds_occupied / beds_total) * 100, 1) if beds_total else 0.0,
            },
        },
    }
