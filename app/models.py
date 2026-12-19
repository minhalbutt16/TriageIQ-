from datetime import datetime
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship
from app.database import Base


class Hospital(Base):
    __tablename__ = "hospitals"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String, unique=True, index=True, nullable=False)
    name = Column(String, unique=True, nullable=False)
    address = Column(Text, nullable=True)
    phone = Column(String, nullable=True)
    email = Column(String, nullable=True)
    hospital_type = Column(String, default="General")  # General, Trauma, Specialty, Clinic
    status = Column(String, default="active")  # active, inactive
    opd_beds_count = Column(Integer, default=4)
    ot_beds_count = Column(Integer, default=3)
    icu_beds_count = Column(Integer, default=4)
    ventilators_count = Column(Integer, default=4)
    ambulances_count = Column(Integer, default=2)
    scan_rooms_count = Column(Integer, default=2)
    pharmacy_units_count = Column(Integer, default=1)
    blood_bank_units_count = Column(Integer, default=1)
    image_url = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.now)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True, nullable=False)
    full_name = Column(String, nullable=False)
    email = Column(String, unique=True, index=True, nullable=True)
    phone = Column(String, nullable=True)
    password_hash = Column(String, nullable=False)
    role = Column(String, nullable=False)  # admin, reception, scan_staff, lab_staff, doctor, hospital_staff, kiosk
    hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=True)
    department = Column(String, nullable=True)  # OPD, OT, ICU, General
    specialty = Column(String, nullable=True)
    status = Column(String, default="available")  # available, in_ot, busy, off_duty
    is_backup = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    must_change_password = Column(Boolean, default=False)
    failed_login_attempts = Column(Integer, default=0)
    locked_until = Column(DateTime, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    hospital = relationship("Hospital")
    doctor_profile = relationship("DoctorProfile", back_populates="user", uselist=False, foreign_keys="DoctorProfile.user_id")


class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    token_hash = Column(String, unique=True, index=True, nullable=False)
    reset_type = Column(String, default="admin_approved")  # email, admin_approved
    status = Column(String, default="pending")  # pending, approved, used, rejected
    approved_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.now)


class DoctorProfile(Base):
    __tablename__ = "doctor_profiles"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), unique=True, nullable=False)
    hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=True)
    department = Column(String, default="OPD")
    specialization = Column(String, nullable=False)
    qualification = Column(String, nullable=True)
    experience_years = Column(Integer, default=0)
    consultation_fee = Column(Float, default=0.0)
    availability_schedule = Column(Text, nullable=True)
    certifications = Column(Text, nullable=True)
    profile_photo_url = Column(String, nullable=True)
    status = Column(String, default="active")  # active, inactive
    created_at = Column(DateTime, default=datetime.now)

    user = relationship("User", back_populates="doctor_profile", foreign_keys=[user_id])
    hospital = relationship("Hospital")
    skill_links = relationship("DoctorSkillMap", back_populates="doctor_profile", cascade="all, delete-orphan")


class DoctorSkill(Base):
    __tablename__ = "doctor_skills"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False)
    is_custom = Column(Boolean, default=False)


class DoctorSkillMap(Base):
    __tablename__ = "doctor_skill_map"

    doctor_profile_id = Column(Integer, ForeignKey("doctor_profiles.id"), primary_key=True)
    skill_id = Column(Integer, ForeignKey("doctor_skills.id"), primary_key=True)
    proficiency_level = Column(String, default="Specialist")
    added_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    doctor_profile = relationship("DoctorProfile", back_populates="skill_links")
    skill = relationship("DoctorSkill")


class Patient(Base):
    __tablename__ = "patients"

    id = Column(Integer, primary_key=True, index=True)
    primary_hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=True)
    temp_token = Column(String, unique=True, index=True, nullable=False)
    mrn = Column(String, unique=True, index=True, nullable=True)  # Permanent Patient ID
    full_name = Column(String, default="Emergency Patient")
    age = Column(Integer, nullable=True)
    gender = Column(String, nullable=True)
    blood_group = Column(String, nullable=True)
    cnic = Column(String, index=True, nullable=True)
    patient_phone = Column(String, index=True, nullable=True)
    arrival_mode = Column(String, default="Walk-in")  # Walk-in, 1122 Ambulance
    is_urgent_bypass = Column(Boolean, default=False)
    bypass_reason = Column(String, nullable=True)  # Unconscious Patient, Guardian Unavailable, 1122 Critical

    # Guardian Details
    guardian_name = Column(String, nullable=True)
    guardian_age = Column(Integer, nullable=True)
    guardian_blood_group = Column(String, nullable=True)
    guardian_address = Column(Text, nullable=True)
    guardian_phone = Column(String, nullable=True)

    # Extended Cross-Hospital Clinical Summary
    allergies_summary = Column(Text, nullable=True)
    chronic_diseases = Column(Text, nullable=True)
    emergency_contact_name = Column(String, nullable=True)
    emergency_contact_phone = Column(String, nullable=True)

    created_at = Column(DateTime, default=datetime.now)

    visits = relationship("Visit", back_populates="patient")


class Bed(Base):
    __tablename__ = "beds"

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=True)
    bed_code = Column(String, unique=True, nullable=False)  # e.g., ICU-01, OT-01, OPD-01
    department = Column(String, nullable=False)  # OPD, OT, ICU
    is_occupied = Column(Boolean, default=False)


class Visit(Base):
    __tablename__ = "visits"

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False)
    stage = Column(String, default="registered")
    # Stages: registered -> in_scan_room -> stabilizing -> report_pending -> report_ready -> transferred -> admitted -> discharged

    ai_severity = Column(String, nullable=True)  # Normal, Serious
    ai_confidence = Column(Float, nullable=True)
    routed_department = Column(String, nullable=True)  # OPD, OT, ICU

    assigned_doctor_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    assigned_bed_id = Column(Integer, ForeignKey("beds.id"), nullable=True)
    bed_warning = Column(String, nullable=True)

    chief_complaint = Column(Text, nullable=True)
    discharge_summary = Column(Text, nullable=True)
    patient_status = Column(String, default="Registered")  # Registered, Admitted, Under Treatment, Critical, Discharged, Deceased, Transferred
    status_reason = Column(Text, nullable=True)
    status_changed_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    deceased_at = Column(DateTime, nullable=True)
    admitted_at = Column(DateTime, default=datetime.now)
    discharged_at = Column(DateTime, nullable=True)

    patient = relationship("Patient", back_populates="visits")
    assigned_doctor = relationship("User", foreign_keys=[assigned_doctor_id])
    assigned_bed = relationship("Bed")
    vitals = relationship("VitalScan", back_populates="visit")
    support_requests = relationship("SupportRequest", back_populates="visit")
    alerts = relationship("DoctorAlert", back_populates="visit")
    treatment_notes = relationship("TreatmentNote", back_populates="visit")


class VitalScan(Base):
    __tablename__ = "vitals_scans"

    id = Column(Integer, primary_key=True, index=True)
    visit_id = Column(Integer, ForeignKey("visits.id"), nullable=False)
    heart_rate = Column(Integer, nullable=False)
    systolic_bp = Column(Integer, nullable=False)
    diastolic_bp = Column(Integer, nullable=False)
    spo2 = Column(Integer, nullable=False)
    temperature = Column(Float, nullable=False)
    pain_score = Column(Integer, default=1)  # 1 to 10
    consciousness = Column(String, default="Alert")  # Alert, Drowsy, Unconscious
    trauma_or_surgery_needed = Column(Boolean, default=False)
    scan_image_note = Column(Text, nullable=True)
    scan_image_path = Column(String, nullable=True)
    recorded_at = Column(DateTime, default=datetime.now)

    visit = relationship("Visit", back_populates="vitals")


class SupportRequest(Base):
    __tablename__ = "support_requests"

    id = Column(Integer, primary_key=True, index=True)
    visit_id = Column(Integer, ForeignKey("visits.id"), nullable=False)
    service_type = Column(String, nullable=False)  # Lab, Blood Bank, Pharmacy
    details = Column(Text, nullable=False)
    status = Column(String, default="pending")  # pending, completed
    result_notes = Column(Text, nullable=True)
    critical_finding = Column(Boolean, default=False)
    requested_at = Column(DateTime, default=datetime.now)
    completed_at = Column(DateTime, nullable=True)

    visit = relationship("Visit", back_populates="support_requests")


class DoctorAlert(Base):
    __tablename__ = "doctor_alerts"

    id = Column(Integer, primary_key=True, index=True)
    visit_id = Column(Integer, ForeignKey("visits.id"), nullable=False)
    doctor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    is_backup_alert = Column(Boolean, default=False)
    status = Column(String, default="pending")  # pending, accepted, declined, timed_out
    created_at = Column(DateTime, default=datetime.now)
    responded_at = Column(DateTime, nullable=True)

    visit = relationship("Visit", back_populates="alerts")
    doctor = relationship("User")


class TreatmentNote(Base):
    __tablename__ = "treatment_notes"

    id = Column(Integer, primary_key=True, index=True)
    visit_id = Column(Integer, ForeignKey("visits.id"), nullable=False)
    doctor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    note_type = Column(String, default="Progress")  # Diagnosis, Medication, Procedure, Progress
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.now)

    visit = relationship("Visit", back_populates="treatment_notes")
    doctor = relationship("User")


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    username = Column(String, nullable=False, default="system")
    role = Column(String, nullable=False, default="system")
    action = Column(String, nullable=False)
    target_type = Column(String, nullable=True)
    target_id = Column(String, nullable=True)
    reason = Column(Text, nullable=True)
    before_snapshot = Column(Text, nullable=True)
    after_snapshot = Column(Text, nullable=True)
    ip_address = Column(String, nullable=True)
    details = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.now)


class Appointment(Base):
    __tablename__ = "appointments"

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False)
    doctor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    scheduled_at = Column(DateTime, nullable=False)
    reason = Column(Text, nullable=True)
    status = Column(String, default="scheduled")  # scheduled, checked_in, completed, cancelled, no_show
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    patient = relationship("Patient")
    doctor = relationship("User", foreign_keys=[doctor_id])


class PatientHistoryEntry(Base):
    __tablename__ = "patient_history_entries"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False)
    visit_id = Column(Integer, ForeignKey("visits.id"), nullable=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=True)
    recorded_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    entry_type = Column(String, default="History")  # Diagnosis, Procedure, History, Note
    summary = Column(String, nullable=False)
    details = Column(Text, nullable=True)
    recorded_at = Column(DateTime, default=datetime.now)
    deleted_at = Column(DateTime, nullable=True)
    deleted_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    deletion_reason = Column(Text, nullable=True)


class DeletionRequest(Base):
    __tablename__ = "deletion_requests"

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False)
    target_table = Column(String, nullable=False)  # patient_history_entries, treatment_notes
    target_record_id = Column(Integer, nullable=False)
    requested_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    reason = Column(Text, nullable=False)
    status = Column(String, default="Pending")  # Pending, Approved, Rejected
    reviewed_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    review_notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    reviewed_at = Column(DateTime, nullable=True)


class DataCorrectionRequest(Base):
    __tablename__ = "data_correction_requests"

    id = Column(Integer, primary_key=True, index=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=True)
    target_table = Column(String, nullable=False)  # patients, visits
    target_record_id = Column(Integer, nullable=False)
    wrong_data = Column(Text, nullable=False)
    correct_data = Column(Text, nullable=False)
    reason = Column(Text, nullable=False)
    status = Column(String, default="Pending")  # Pending, Approved, Rejected, Corrected
    requested_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    reviewed_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    review_notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    reviewed_at = Column(DateTime, nullable=True)


class PatientAllergy(Base):
    __tablename__ = "patient_allergies"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False)
    allergen = Column(String, nullable=False)
    severity = Column(String, default="Moderate")  # Mild, Moderate, Severe, Life-Threatening
    reaction = Column(Text, nullable=True)
    recorded_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    recorded_at = Column(DateTime, default=datetime.now)


class Prescription(Base):
    __tablename__ = "prescriptions"

    id = Column(Integer, primary_key=True, index=True)
    visit_id = Column(Integer, ForeignKey("visits.id"), nullable=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False)
    doctor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=True)
    notes = Column(Text, nullable=True)
    prescribed_at = Column(DateTime, default=datetime.now)

    medications = relationship("Medication", back_populates="prescription", cascade="all, delete-orphan")


class Medication(Base):
    __tablename__ = "medications"

    id = Column(Integer, primary_key=True, index=True)
    prescription_id = Column(Integer, ForeignKey("prescriptions.id"), nullable=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False)
    drug_name = Column(String, nullable=False)
    dosage = Column(String, nullable=False)
    frequency = Column(String, nullable=False)
    duration_days = Column(Integer, default=5)
    is_high_risk = Column(Boolean, default=False)
    status = Column(String, default="active")  # active, completed, stopped

    prescription = relationship("Prescription", back_populates="medications")


class LabReport(Base):
    __tablename__ = "lab_reports"

    id = Column(Integer, primary_key=True, index=True)
    visit_id = Column(Integer, ForeignKey("visits.id"), nullable=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False)
    hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=True)
    test_name = Column(String, nullable=False)
    result_summary = Column(Text, nullable=False)
    file_url = Column(String, nullable=True)
    is_critical = Column(Boolean, default=False)
    verified_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    reported_at = Column(DateTime, default=datetime.now)


class QRCodeRecord(Base):
    __tablename__ = "qr_codes"

    id = Column(Integer, primary_key=True, index=True)
    qr_uid = Column(String, unique=True, index=True, nullable=False)
    entity_type = Column(String, nullable=False)  # patient, doctor
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=True)
    doctor_profile_id = Column(Integer, ForeignKey("doctor_profiles.id"), nullable=True)
    hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=True)
    status = Column(String, default="active")  # active, revoked, expired
    expires_at = Column(DateTime, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.now)
    revoked_at = Column(DateTime, nullable=True)


class PatientSharingConsent(Base):
    __tablename__ = "patient_sharing_consents"

    id = Column(Integer, primary_key=True, index=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), unique=True, nullable=False)
    allow_cross_hospital_access = Column(Boolean, default=True)
    share_full_history = Column(Boolean, default=True)
    share_medications = Column(Boolean, default=True)
    share_lab_reports = Column(Boolean, default=True)
    emergency_override_allowed = Column(Boolean, default=True)
    updated_at = Column(DateTime, default=datetime.now)


class CrossHospitalAccessLog(Base):
    __tablename__ = "cross_hospital_access_logs"

    id = Column(Integer, primary_key=True, index=True)
    qr_uid = Column(String, nullable=False)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False)
    scanning_hospital_id = Column(Integer, ForeignKey("hospitals.id"), nullable=True)
    scanned_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    purpose = Column(String, default="Consultation")
    consent_level_granted = Column(String, default="full")  # full, limited, denied
    accessed_at = Column(DateTime, default=datetime.now)
