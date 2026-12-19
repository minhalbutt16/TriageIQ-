from sqlalchemy.orm import Session
from app.auth import hash_password
from app.models import Bed, DoctorProfile, DoctorSkill, DoctorSkillMap, Hospital, User

PREDEFINED_SKILLS = [
    "Cardiology",
    "Surgery",
    "Pediatrics",
    "Gynecology",
    "Orthopedics",
    "Dermatology",
    "Emergency Care",
    "Anesthesia",
    "Radiology",
    "General Medicine",
]


def seed_initial_data(db: Session):
    # 0. Seed default Hospital
    default_hospital = db.query(Hospital).filter(Hospital.code == "HOSP-01").first()
    if not default_hospital:
        default_hospital = Hospital(
            code="HOSP-01",
            name="TriageIQ General Hospital",
            address="Circular Road, Narowal, Pakistan",
            phone="+92-542-400001",
            email="info@triageiq.hospital.pk",
            hospital_type="General",
            status="active",
            image_url="/static/images/hospital_hero.jpg",
        )
        db.add(default_hospital)
        db.flush()
    elif not default_hospital.image_url:
        default_hospital.image_url = "/static/images/hospital_hero.jpg"

    # 1. Seed Staff & Doctors if users table is empty
    if db.query(User).count() == 0:
        default_users = [
            User(
                username="admin",
                full_name="Hospital System Admin",
                email="admin@triageiq.hospital.pk",
                password_hash=hash_password("admin123"),
                role="admin",
                hospital_id=default_hospital.id,
                department="General",
                specialty="Administration",
            ),
            User(
                username="reception1",
                full_name="Ayesha Khan (Reception)",
                email="reception1@triageiq.hospital.pk",
                password_hash=hash_password("1234"),
                role="reception",
                hospital_id=default_hospital.id,
                department="General",
                specialty="Front Desk",
            ),
            User(
                username="scan1",
                full_name="Bilal Ahmed (Scan Room)",
                email="scan1@triageiq.hospital.pk",
                password_hash=hash_password("1234"),
                role="scan_staff",
                hospital_id=default_hospital.id,
                department="General",
                specialty="Diagnostics & Triage",
            ),
            User(
                username="lab1",
                full_name="Zainab Fatima (Lab & Blood Bank)",
                email="lab1@triageiq.hospital.pk",
                password_hash=hash_password("1234"),
                role="lab_staff",
                hospital_id=default_hospital.id,
                department="General",
                specialty="Pathology & Blood Bank",
            ),
            User(
                username="dr_opd1",
                full_name="Dr. Hassan Raza",
                email="dr.hassan@triageiq.hospital.pk",
                password_hash=hash_password("1234"),
                role="doctor",
                hospital_id=default_hospital.id,
                department="OPD",
                specialty="General Physician",
                status="available",
                is_backup=False,
            ),
            User(
                username="dr_opd2",
                full_name="Dr. Sana Malik",
                email="dr.sana@triageiq.hospital.pk",
                password_hash=hash_password("1234"),
                role="doctor",
                hospital_id=default_hospital.id,
                department="OPD",
                specialty="General Physician",
                status="available",
                is_backup=True,
            ),
            User(
                username="dr_ot1",
                full_name="Dr. Usman Tariq",
                email="dr.usman@triageiq.hospital.pk",
                password_hash=hash_password("1234"),
                role="doctor",
                hospital_id=default_hospital.id,
                department="OT",
                specialty="General Surgeon",
                status="available",
                is_backup=False,
            ),
            User(
                username="dr_ot2",
                full_name="Dr. Mariam Qureshi",
                email="dr.mariam@triageiq.hospital.pk",
                password_hash=hash_password("1234"),
                role="doctor",
                hospital_id=default_hospital.id,
                department="OT",
                specialty="Trauma Surgeon",
                status="available",
                is_backup=True,
            ),
            User(
                username="dr_icu1",
                full_name="Dr. Kamran Siddiqui",
                email="dr.kamran@triageiq.hospital.pk",
                password_hash=hash_password("1234"),
                role="doctor",
                hospital_id=default_hospital.id,
                department="ICU",
                specialty="Critical Care Specialist",
                status="available",
                is_backup=False,
            ),
            User(
                username="dr_icu2",
                full_name="Dr. Hina Nawaz",
                email="dr.hina@triageiq.hospital.pk",
                password_hash=hash_password("1234"),
                role="doctor",
                hospital_id=default_hospital.id,
                department="ICU",
                specialty="Intensivist",
                status="available",
                is_backup=True,
            ),
        ]
        db.add_all(default_users)
        db.flush()

    # Backfill hospital_id on existing users
    for u in db.query(User).filter(User.hospital_id.is_(None)).all():
        u.hospital_id = default_hospital.id

    # 2. Seed Bedside Kiosk account if missing
    if not db.query(User).filter(User.username == "kiosk1").first():
        db.add(
            User(
                username="kiosk1",
                full_name="Bedside Monitor Kiosk",
                password_hash=hash_password("1234"),
                role="kiosk",
                hospital_id=default_hospital.id,
                department="General",
                specialty="Read-Only Bedside Display",
            )
        )

    # 3. Seed Hospital Beds if beds table is empty
    if db.query(Bed).count() == 0:
        default_beds = [
            Bed(hospital_id=default_hospital.id, bed_code="OPD-01", department="OPD"),
            Bed(hospital_id=default_hospital.id, bed_code="OPD-02", department="OPD"),
            Bed(hospital_id=default_hospital.id, bed_code="OPD-03", department="OPD"),
            Bed(hospital_id=default_hospital.id, bed_code="OPD-04", department="OPD"),
            Bed(hospital_id=default_hospital.id, bed_code="OT-01", department="OT"),
            Bed(hospital_id=default_hospital.id, bed_code="OT-02", department="OT"),
            Bed(hospital_id=default_hospital.id, bed_code="OT-03", department="OT"),
            Bed(hospital_id=default_hospital.id, bed_code="ICU-01", department="ICU"),
            Bed(hospital_id=default_hospital.id, bed_code="ICU-02", department="ICU"),
            Bed(hospital_id=default_hospital.id, bed_code="ICU-03", department="ICU"),
            Bed(hospital_id=default_hospital.id, bed_code="ICU-04", department="ICU"),
        ]
        db.add_all(default_beds)
    else:
        for b in db.query(Bed).filter(Bed.hospital_id.is_(None)).all():
            b.hospital_id = default_hospital.id

    # 4. Seed Predefined Doctor Skills
    skill_objs: dict[str, DoctorSkill] = {}
    for skill_name in PREDEFINED_SKILLS:
        skill = db.query(DoctorSkill).filter(DoctorSkill.name == skill_name).first()
        if not skill:
            skill = DoctorSkill(name=skill_name, is_custom=False)
            db.add(skill)
            db.flush()
        skill_objs[skill_name] = skill

    # 5. Ensure DoctorProfiles exist for seeded doctors
    dept_skill_defaults = {
        "OPD": ["General Medicine"],
        "OT": ["Surgery", "Anesthesia"],
        "ICU": ["Emergency Care", "Cardiology"],
    }
    doc_photo_defaults = {
        "dr_opd1": "/static/images/doc_hassan.svg",
        "dr_opd2": "/static/images/doc_sana.jpg",
        "dr_ot1": "/static/images/doc_usman.jpg",
        "dr_ot2": "/static/images/doc_mariam.jpg",
        "dr_icu1": "/static/images/doc_kamran.jpg",
        "dr_icu2": "/static/images/doc_hina.svg",
    }
    for doc in db.query(User).filter(User.role == "doctor").all():
        profile = db.query(DoctorProfile).filter(DoctorProfile.user_id == doc.id).first()
        if not profile:
            profile = DoctorProfile(
                user_id=doc.id,
                hospital_id=doc.hospital_id or default_hospital.id,
                department=doc.department or "OPD",
                specialization=doc.specialty or "General Physician",
                qualification="MBBS, FCPS",
                experience_years=7 if not doc.is_backup else 5,
                consultation_fee=1500.0,
                availability_schedule="Mon-Sat 08:00-20:00",
                profile_photo_url=doc_photo_defaults.get(doc.username),
                status="active",
            )
            db.add(profile)
            db.flush()
            for s_name in dept_skill_defaults.get(profile.department, ["General Medicine"]):
                if s_name in skill_objs:
                    db.add(DoctorSkillMap(doctor_profile_id=profile.id, skill_id=skill_objs[s_name].id))
        elif not profile.profile_photo_url and doc.username in doc_photo_defaults:
            profile.profile_photo_url = doc_photo_defaults[doc.username]

    db.commit()
