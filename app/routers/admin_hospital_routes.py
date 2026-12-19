from typing import Literal, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from app.auth import (
    generate_strong_temp_password,
    hash_password,
    log_audit,
    require_roles,
    validate_password_strength,
)
from app.database import get_db
from app.models import Bed, DoctorProfile, DoctorSkill, DoctorSkillMap, Hospital, User, Visit

router = APIRouter(prefix="/api", tags=["Module 1: Hospitals, Admin Users & Doctor Skills"])

ALLOWED_ROLES = {"admin", "reception", "scan_staff", "lab_staff", "doctor", "hospital_staff", "kiosk"}


class HospitalCreateRequest(BaseModel):
    code: str = Field(..., min_length=2, max_length=32)
    name: str = Field(..., min_length=2, max_length=150)
    address: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    hospital_type: Literal["General", "Trauma", "Specialty", "Clinic"] = "General"
    status: Literal["active", "inactive"] = "active"
    image_url: Optional[str] = None
    opd_beds_count: int = Field(4, ge=0, le=2000)
    ot_beds_count: int = Field(3, ge=0, le=2000)
    icu_beds_count: int = Field(4, ge=0, le=2000)
    ventilators_count: int = Field(4, ge=0, le=2000)
    ambulances_count: int = Field(2, ge=0, le=500)
    scan_rooms_count: int = Field(2, ge=0, le=200)
    pharmacy_units_count: int = Field(1, ge=0, le=200)
    blood_bank_units_count: int = Field(1, ge=0, le=200)


class HospitalUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=150)
    address: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    hospital_type: Optional[Literal["General", "Trauma", "Specialty", "Clinic"]] = None
    status: Optional[Literal["active", "inactive"]] = None
    image_url: Optional[str] = None
    opd_beds_count: Optional[int] = Field(default=None, ge=0, le=2000)
    ot_beds_count: Optional[int] = Field(default=None, ge=0, le=2000)
    icu_beds_count: Optional[int] = Field(default=None, ge=0, le=2000)
    ventilators_count: Optional[int] = Field(default=None, ge=0, le=2000)
    ambulances_count: Optional[int] = Field(default=None, ge=0, le=500)
    scan_rooms_count: Optional[int] = Field(default=None, ge=0, le=200)
    pharmacy_units_count: Optional[int] = Field(default=None, ge=0, le=200)
    blood_bank_units_count: Optional[int] = Field(default=None, ge=0, le=200)


class HospitalResourcesUpdateRequest(BaseModel):
    opd_beds_count: int = Field(..., ge=0, le=2000)
    ot_beds_count: int = Field(..., ge=0, le=2000)
    icu_beds_count: int = Field(..., ge=0, le=2000)
    ventilators_count: int = Field(..., ge=0, le=2000)
    ambulances_count: int = Field(..., ge=0, le=500)
    scan_rooms_count: int = Field(..., ge=0, le=200)
    pharmacy_units_count: int = Field(..., ge=0, le=200)
    blood_bank_units_count: int = Field(..., ge=0, le=200)


class AdminCreateUserRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)
    full_name: str = Field(..., min_length=2, max_length=120)
    email: Optional[str] = None
    phone: Optional[str] = None
    role: Literal["admin", "reception", "scan_staff", "lab_staff", "doctor", "hospital_staff", "kiosk"]
    hospital_id: Optional[int] = None
    department: Optional[str] = "General"
    specialty: Optional[str] = None
    password: Optional[str] = None


class AdminUserStatusUpdate(BaseModel):
    is_active: bool
    unlock: bool = True


class AssignHospitalRequest(BaseModel):
    hospital_id: int
    department: Optional[str] = None


class DoctorRegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)
    full_name: str = Field(..., min_length=2, max_length=120)
    email: Optional[str] = None
    phone: Optional[str] = None
    hospital_id: int
    department: str = Field("OPD", min_length=2, max_length=50)
    specialization: str = Field(..., min_length=2, max_length=120)
    qualification: Optional[str] = None
    experience_years: int = Field(0, ge=0, le=70)
    consultation_fee: float = Field(0.0, ge=0.0, le=100000.0)
    availability_schedule: Optional[str] = "Mon-Sat 09:00-17:00"
    certifications: Optional[str] = None
    profile_photo_url: Optional[str] = None
    is_backup: bool = False
    password: Optional[str] = None
    skills: list[str] = Field(default_factory=list)


class DoctorUpdateRequest(BaseModel):
    full_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    hospital_id: Optional[int] = None
    department: Optional[str] = None
    specialization: Optional[str] = None
    qualification: Optional[str] = None
    experience_years: Optional[int] = Field(default=None, ge=0, le=70)
    consultation_fee: Optional[float] = Field(default=None, ge=0.0, le=100000.0)
    availability_schedule: Optional[str] = None
    certifications: Optional[str] = None
    profile_photo_url: Optional[str] = None
    status: Optional[Literal["active", "inactive"]] = None


class AddDoctorSkillRequest(BaseModel):
    skill_name: str = Field(..., min_length=2, max_length=80)
    proficiency_level: str = Field("Specialist", max_length=40)


def _sync_hospital_beds(db: Session, hospital: Hospital) -> None:
    targets = [
        ("OPD", int(hospital.opd_beds_count or 0)),
        ("OT", int(hospital.ot_beds_count or 0)),
        ("ICU", int(hospital.icu_beds_count or 0)),
    ]
    for dept, target_count in targets:
        existing = (
            db.query(Bed)
            .filter(Bed.hospital_id == hospital.id, Bed.department == dept)
            .order_by(Bed.id.asc())
            .all()
        )
        current_count = len(existing)
        if target_count > current_count:
            needed = target_count - current_count
            idx = max(1, current_count + 1)
            for _ in range(needed):
                while True:
                    candidate = f"{hospital.code}-{dept}-{idx:02d}"
                    if not db.query(Bed).filter(Bed.bed_code == candidate).first():
                        break
                    idx += 1
                db.add(Bed(hospital_id=hospital.id, bed_code=candidate, department=dept, is_occupied=False))
                db.flush()
                idx += 1
        elif target_count < current_count:
            occupied_beds = [b for b in existing if b.is_occupied]
            if len(occupied_beds) > target_count:
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot reduce {dept} beds to {target_count}: {len(occupied_beds)} {dept} bed(s) are currently occupied.",
                )
            to_remove_count = current_count - target_count
            unoccupied_desc = [b for b in reversed(existing) if not b.is_occupied]
            for b in unoccupied_desc[:to_remove_count]:
                db.query(Visit).filter(Visit.assigned_bed_id == b.id).update({"assigned_bed_id": None})
                db.delete(b)
            db.flush()


def _serialize_hospital(h: Hospital, db: Optional[Session] = None) -> dict:
    bed_summary = None
    if db is not None:
        beds = db.query(Bed).filter(Bed.hospital_id == h.id).all()
        by_dept = {}
        for dept in ("OPD", "OT", "ICU"):
            d_beds = [b for b in beds if b.department == dept]
            by_dept[dept] = {
                "total": len(d_beds),
                "occupied": sum(1 for b in d_beds if b.is_occupied),
                "available": sum(1 for b in d_beds if not b.is_occupied),
            }
        bed_summary = {
            "total": len(beds),
            "occupied": sum(1 for b in beds if b.is_occupied),
            "available": sum(1 for b in beds if not b.is_occupied),
            "by_department": by_dept,
        }
    return {
        "id": h.id,
        "code": h.code,
        "name": h.name,
        "address": h.address,
        "phone": h.phone,
        "email": h.email,
        "hospital_type": h.hospital_type,
        "status": h.status,
        "image_url": h.image_url or "/static/images/hospital_hero.jpg",
        "opd_beds_count": h.opd_beds_count if h.opd_beds_count is not None else 4,
        "ot_beds_count": h.ot_beds_count if h.ot_beds_count is not None else 3,
        "icu_beds_count": h.icu_beds_count if h.icu_beds_count is not None else 4,
        "ventilators_count": h.ventilators_count if h.ventilators_count is not None else 4,
        "ambulances_count": h.ambulances_count if h.ambulances_count is not None else 2,
        "scan_rooms_count": h.scan_rooms_count if h.scan_rooms_count is not None else 2,
        "pharmacy_units_count": h.pharmacy_units_count if h.pharmacy_units_count is not None else 1,
        "blood_bank_units_count": h.blood_bank_units_count if h.blood_bank_units_count is not None else 1,
        "bed_summary": bed_summary,
        "created_at": h.created_at.strftime("%Y-%m-%d %H:%M") if h.created_at else None,
    }


def _serialize_doctor(u: User, db: Session) -> dict:
    p = u.doctor_profile
    hosp = db.query(Hospital).filter(Hospital.id == (p.hospital_id if p else u.hospital_id)).first()
    skills = []
    if p:
        for link in p.skill_links:
            skills.append({
                "skill_id": link.skill_id,
                "name": link.skill.name,
                "proficiency_level": link.proficiency_level,
                "is_custom": link.skill.is_custom,
            })
    return {
        "user_id": u.id,
        "profile_id": p.id if p else None,
        "username": u.username,
        "full_name": u.full_name,
        "email": u.email,
        "phone": u.phone,
        "hospital_id": p.hospital_id if p else u.hospital_id,
        "hospital_name": hosp.name if hosp else None,
        "department": p.department if p else u.department,
        "specialization": p.specialization if p else u.specialty,
        "qualification": p.qualification if p else None,
        "experience_years": p.experience_years if p else 0,
        "consultation_fee": p.consultation_fee if p else 0.0,
        "availability_schedule": p.availability_schedule if p else None,
        "certifications": p.certifications if p else None,
        "profile_photo_url": p.profile_photo_url if p else None,
        "availability_status": u.status,
        "account_status": p.status if p else ("active" if u.is_active else "inactive"),
        "is_active": u.is_active,
        "is_backup": u.is_backup,
        "skills": skills,
    }


def _attach_skills(db: Session, profile: DoctorProfile, skill_names: list[str], added_by: int):
    for raw_name in skill_names:
        clean = raw_name.strip()
        if not clean:
            continue
        skill = db.query(DoctorSkill).filter(DoctorSkill.name.ilike(clean)).first()
        if not skill:
            skill = DoctorSkill(name=clean, is_custom=True)
            db.add(skill)
            db.flush()
        exists = (
            db.query(DoctorSkillMap)
            .filter(DoctorSkillMap.doctor_profile_id == profile.id, DoctorSkillMap.skill_id == skill.id)
            .first()
        )
        if not exists:
            db.add(DoctorSkillMap(doctor_profile_id=profile.id, skill_id=skill.id, added_by=added_by))


# --- Public Showcase Feed (No PHI/PII — powers Live 3D Landing Page) ---
@router.get("/public/showcase")
def get_public_showcase(db: Session = Depends(get_db)):
    hospitals = db.query(Hospital).filter(Hospital.status == "active").order_by(Hospital.id.asc()).all()
    hosp_cards = [_serialize_hospital(h, db) for h in hospitals]
    doctors = db.query(User).filter(User.role == "doctor", User.is_active == True).order_by(User.id.asc()).all()  # noqa: E712
    doc_cards = []
    for u in doctors:
        p = u.doctor_profile
        hosp = db.query(Hospital).filter(Hospital.id == (p.hospital_id if p else u.hospital_id)).first()
        doc_cards.append({
            "user_id": u.id,
            "full_name": u.full_name,
            "hospital_name": hosp.name if hosp else "TriageIQ Hospital",
            "department": p.department if p else u.department,
            "specialization": p.specialization if p else u.specialty,
            "qualification": p.qualification if p else "MBBS, FCPS",
            "experience_years": p.experience_years if p else 5,
            "availability_schedule": p.availability_schedule if p else "24/7 Rotational",
            "availability_status": u.status,
            "profile_photo_url": (p.profile_photo_url if p else None) or "/static/images/doc_kamran.jpg",
            "skills": [link.skill.name for link in p.skill_links] if p else [],
        })

    all_beds = db.query(Bed).all()
    return {
        "metrics": {
            "active_hospitals": len(hospitals),
            "total_doctors": len(doctors),
            "available_doctors": sum(1 for d in doctors if d.status == "available"),
            "beds_total": len(all_beds),
            "beds_available": sum(1 for b in all_beds if not b.is_occupied),
            "beds_occupied": sum(1 for b in all_beds if b.is_occupied),
            "total_visits_handled": db.query(Visit).count(),
            "ventilators_total": sum(h.ventilators_count or 0 for h in hospitals),
            "ambulances_total": sum(h.ambulances_count or 0 for h in hospitals),
        },
        "hospitals": [
            {
                "id": h["id"],
                "code": h["code"],
                "name": h["name"],
                "hospital_type": h["hospital_type"],
                "address": h["address"],
                "image_url": h["image_url"],
                "bed_summary": h["bed_summary"],
                "ventilators_count": h["ventilators_count"],
                "ambulances_count": h["ambulances_count"],
                "scan_rooms_count": h["scan_rooms_count"],
            }
            for h in hosp_cards
        ],
        "doctors": doc_cards,
    }


# --- Hospital Endpoints ---
@router.get("/hospitals")
def list_hospitals(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "reception", "scan_staff", "lab_staff", "doctor", "hospital_staff")),
):
    hospitals = db.query(Hospital).order_by(Hospital.id.asc()).all()
    return [_serialize_hospital(h, db) for h in hospitals]


@router.post("/hospitals")
def create_hospital(
    body: HospitalCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    code_clean = body.code.strip().upper()
    if db.query(Hospital).filter((Hospital.code == code_clean) | (Hospital.name == body.name.strip())).first():
        raise HTTPException(status_code=400, detail="Hospital code or name already exists")

    h = Hospital(
        code=code_clean,
        name=body.name.strip(),
        address=body.address,
        phone=body.phone,
        email=body.email,
        hospital_type=body.hospital_type,
        status=body.status,
        image_url=body.image_url or "/static/images/hospital_branch.svg",
        opd_beds_count=body.opd_beds_count,
        ot_beds_count=body.ot_beds_count,
        icu_beds_count=body.icu_beds_count,
        ventilators_count=body.ventilators_count,
        ambulances_count=body.ambulances_count,
        scan_rooms_count=body.scan_rooms_count,
        pharmacy_units_count=body.pharmacy_units_count,
        blood_bank_units_count=body.blood_bank_units_count,
    )
    db.add(h)
    db.flush()
    _sync_hospital_beds(db, h)
    log_audit(
        db,
        current_user,
        "CREATE_HOSPITAL",
        "hospital",
        str(h.id),
        f"{h.name} | beds OPD={h.opd_beds_count}, OT={h.ot_beds_count}, ICU={h.icu_beds_count}",
        hospital_id=h.id,
    )
    db.commit()
    db.refresh(h)
    return _serialize_hospital(h, db)


@router.put("/hospitals/{hospital_id}")
def update_hospital(
    hospital_id: int,
    body: HospitalUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    h = db.query(Hospital).filter(Hospital.id == hospital_id).first()
    if not h:
        raise HTTPException(status_code=404, detail="Hospital not found")

    for k, v in body.model_dump(exclude_unset=True).items():
        if v is not None:
            setattr(h, k, v)
    _sync_hospital_beds(db, h)
    log_audit(db, current_user, "UPDATE_HOSPITAL", "hospital", str(h.id), h.name, hospital_id=h.id)
    db.commit()
    db.refresh(h)
    return _serialize_hospital(h, db)


@router.put("/hospitals/{hospital_id}/resources")
def update_hospital_resources(
    hospital_id: int,
    body: HospitalResourcesUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "hospital_staff")),
):
    h = db.query(Hospital).filter(Hospital.id == hospital_id).first()
    if not h:
        raise HTTPException(status_code=404, detail="Hospital not found")
    if current_user.role != "admin" and current_user.hospital_id != h.id:
        raise HTTPException(status_code=403, detail="Hospital staff can only configure resources for their assigned hospital.")

    before = {
        "opd_beds_count": h.opd_beds_count,
        "ot_beds_count": h.ot_beds_count,
        "icu_beds_count": h.icu_beds_count,
        "ventilators_count": h.ventilators_count,
        "ambulances_count": h.ambulances_count,
        "scan_rooms_count": h.scan_rooms_count,
        "pharmacy_units_count": h.pharmacy_units_count,
        "blood_bank_units_count": h.blood_bank_units_count,
    }
    for k, v in body.model_dump().items():
        setattr(h, k, v)
    _sync_hospital_beds(db, h)
    log_audit(
        db,
        current_user,
        "UPDATE_HOSPITAL_RESOURCES",
        "hospital",
        str(h.id),
        details=f"Synced beds/resources for {h.code}",
        hospital_id=h.id,
        before_snapshot=before,
        after_snapshot=body.model_dump(),
    )
    db.commit()
    db.refresh(h)
    return _serialize_hospital(h, db)


@router.patch("/hospitals/{hospital_id}/status")
def toggle_hospital_status(
    hospital_id: int,
    status_val: Literal["active", "inactive"] = Query(..., alias="status"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    h = db.query(Hospital).filter(Hospital.id == hospital_id).first()
    if not h:
        raise HTTPException(status_code=404, detail="Hospital not found")
    h.status = status_val
    log_audit(db, current_user, "SET_HOSPITAL_STATUS", "hospital", str(h.id), status_val, hospital_id=h.id)
    db.commit()
    return _serialize_hospital(h, db)


# --- Admin User Management Endpoints ---
@router.get("/admin/users")
def list_all_users(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    users = db.query(User).order_by(User.id.desc()).all()
    return [
        {
            "id": u.id,
            "username": u.username,
            "full_name": u.full_name,
            "email": u.email,
            "phone": u.phone,
            "role": u.role,
            "hospital_id": u.hospital_id,
            "department": u.department,
            "specialty": u.specialty,
            "is_active": u.is_active,
            "must_change_password": bool(u.must_change_password),
            "failed_login_attempts": u.failed_login_attempts or 0,
            "is_locked": bool(u.locked_until),
        }
        for u in users
    ]


@router.post("/admin/users")
def admin_create_user(
    body: AdminCreateUserRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    uname = body.username.strip()
    if db.query(User).filter(User.username == uname).first():
        raise HTTPException(status_code=400, detail="Username already exists")
    if body.email and db.query(User).filter(User.email == body.email.strip()).first():
        raise HTTPException(status_code=400, detail="Email already registered")
    if body.hospital_id and not db.query(Hospital).filter(Hospital.id == body.hospital_id).first():
        raise HTTPException(status_code=404, detail="Assigned hospital not found")

    temp_pw = body.password or generate_strong_temp_password()
    validate_password_strength(temp_pw)

    u = User(
        username=uname,
        full_name=body.full_name.strip(),
        email=body.email.strip() if body.email else None,
        phone=body.phone,
        password_hash=hash_password(temp_pw),
        role=body.role,
        hospital_id=body.hospital_id or current_user.hospital_id,
        department=body.department,
        specialty=body.specialty,
        is_active=True,
        must_change_password=True,
        created_by=current_user.id,
    )
    db.add(u)
    db.flush()
    log_audit(db, current_user, "CREATE_USER", "user", str(u.id), f"role={u.role}, username={u.username}")
    db.commit()
    return {
        "message": "User account created. Temporary password must be changed on first login.",
        "user_id": u.id,
        "username": u.username,
        "role": u.role,
        "hospital_id": u.hospital_id,
        "temporary_password": temp_pw,
        "must_change_password": True,
    }


@router.patch("/admin/users/{user_id}/status")
def admin_update_user_status(
    user_id: int,
    body: AdminUserStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found")
    u.is_active = body.is_active
    if body.unlock:
        u.failed_login_attempts = 0
        u.locked_until = None
    if u.doctor_profile:
        u.doctor_profile.status = "active" if body.is_active else "inactive"
    log_audit(db, current_user, "UPDATE_USER_STATUS", "user", str(u.id), f"is_active={body.is_active}, unlock={body.unlock}")
    db.commit()
    return {"message": f"User {u.username} updated", "is_active": u.is_active}


@router.patch("/admin/users/{user_id}/assign-hospital")
def admin_assign_hospital(
    user_id: int,
    body: AssignHospitalRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found")
    h = db.query(Hospital).filter(Hospital.id == body.hospital_id).first()
    if not h:
        raise HTTPException(status_code=404, detail="Hospital not found")
    u.hospital_id = h.id
    if body.department:
        u.department = body.department
    if u.doctor_profile:
        u.doctor_profile.hospital_id = h.id
        if body.department:
            u.doctor_profile.department = body.department
    log_audit(db, current_user, "ASSIGN_HOSPITAL", "user", str(u.id), f"hospital={h.code}")
    db.commit()
    return {"message": f"Assigned {u.username} to {h.name}"}


# --- Doctor Registration & Skills ---
@router.get("/doctors")
def list_registered_doctors(
    hospital_id: Optional[int] = None,
    skill: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "reception", "scan_staff", "lab_staff", "doctor", "hospital_staff")),
):
    query = db.query(User).filter(User.role == "doctor")
    if hospital_id is not None:
        query = query.filter(User.hospital_id == hospital_id)
    doctors = [_serialize_doctor(u, db) for u in query.order_by(User.id.desc()).all()]
    if skill:
        s_low = skill.strip().lower()
        doctors = [
            d for d in doctors
            if s_low in (d["specialization"] or "").lower()
            or any(s_low in sk["name"].lower() for sk in d["skills"])
        ]
    return doctors


@router.get("/doctors/{doctor_id}")
def get_doctor_profile(
    doctor_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "reception", "scan_staff", "lab_staff", "doctor", "hospital_staff")),
):
    u = db.query(User).filter(User.id == doctor_id, User.role == "doctor").first()
    if not u:
        raise HTTPException(status_code=404, detail="Doctor not found")
    return _serialize_doctor(u, db)


@router.post("/doctors")
def register_doctor(
    body: DoctorRegisterRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    uname = body.username.strip()
    if db.query(User).filter(User.username == uname).first():
        raise HTTPException(status_code=400, detail="Doctor username already exists")
    if body.email and db.query(User).filter(User.email == body.email.strip()).first():
        raise HTTPException(status_code=400, detail="Doctor email already registered")
    if not db.query(Hospital).filter(Hospital.id == body.hospital_id).first():
        raise HTTPException(status_code=404, detail="Assigned hospital not found")

    temp_pw = body.password or generate_strong_temp_password()
    validate_password_strength(temp_pw)

    u = User(
        username=uname,
        full_name=body.full_name.strip(),
        email=body.email.strip() if body.email else None,
        phone=body.phone,
        password_hash=hash_password(temp_pw),
        role="doctor",
        hospital_id=body.hospital_id,
        department=body.department,
        specialty=body.specialization,
        status="available",
        is_backup=body.is_backup,
        is_active=True,
        must_change_password=True,
        created_by=current_user.id,
    )
    db.add(u)
    db.flush()

    profile = DoctorProfile(
        user_id=u.id,
        hospital_id=body.hospital_id,
        department=body.department,
        specialization=body.specialization.strip(),
        qualification=body.qualification,
        experience_years=body.experience_years,
        consultation_fee=body.consultation_fee,
        availability_schedule=body.availability_schedule,
        certifications=body.certifications,
        profile_photo_url=body.profile_photo_url,
        status="active",
    )
    db.add(profile)
    db.flush()

    _attach_skills(db, profile, body.skills or [body.specialization], current_user.id)
    log_audit(db, current_user, "REGISTER_DOCTOR", "user", str(u.id), f"{u.full_name} ({body.specialization})", hospital_id=body.hospital_id)
    db.commit()
    db.refresh(u)
    res = _serialize_doctor(u, db)
    res["temporary_password"] = temp_pw
    return res


@router.put("/doctors/{doctor_id}")
def update_doctor_profile(
    doctor_id: int,
    body: DoctorUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    u = db.query(User).filter(User.id == doctor_id, User.role == "doctor").first()
    if not u:
        raise HTTPException(status_code=404, detail="Doctor not found")
    p = u.doctor_profile
    if not p:
        p = DoctorProfile(user_id=u.id, hospital_id=u.hospital_id, department=u.department or "OPD", specialization=u.specialty or "General")
        db.add(p)
        db.flush()

    data = body.model_dump(exclude_unset=True)
    for user_field in ("full_name", "email", "phone", "hospital_id", "department"):
        if user_field in data and data[user_field] is not None:
            setattr(u, user_field, data[user_field])
    if "specialization" in data and data["specialization"]:
        u.specialty = data["specialization"]

    for prof_field in ("hospital_id", "department", "specialization", "qualification", "experience_years", "consultation_fee", "availability_schedule", "certifications", "profile_photo_url", "status"):
        if prof_field in data and data[prof_field] is not None:
            setattr(p, prof_field, data[prof_field])
    if "status" in data and data["status"] is not None:
        u.is_active = data["status"] == "active"

    log_audit(db, current_user, "UPDATE_DOCTOR", "user", str(u.id), u.full_name, hospital_id=u.hospital_id)
    db.commit()
    db.refresh(u)
    return _serialize_doctor(u, db)


@router.get("/skills")
def list_all_skills(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "reception", "doctor", "hospital_staff")),
):
    return [{"id": s.id, "name": s.name, "is_custom": s.is_custom} for s in db.query(DoctorSkill).order_by(DoctorSkill.name).all()]


@router.post("/doctors/{doctor_id}/skills")
def add_doctor_skill(
    doctor_id: int,
    body: AddDoctorSkillRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    u = db.query(User).filter(User.id == doctor_id, User.role == "doctor").first()
    if not u or not u.doctor_profile:
        raise HTTPException(status_code=404, detail="Doctor profile not found")

    clean = body.skill_name.strip()
    skill = db.query(DoctorSkill).filter(DoctorSkill.name.ilike(clean)).first()
    if not skill:
        skill = DoctorSkill(name=clean, is_custom=True)
        db.add(skill)
        db.flush()

    existing = (
        db.query(DoctorSkillMap)
        .filter(DoctorSkillMap.doctor_profile_id == u.doctor_profile.id, DoctorSkillMap.skill_id == skill.id)
        .first()
    )
    if existing:
        existing.proficiency_level = body.proficiency_level
    else:
        db.add(DoctorSkillMap(doctor_profile_id=u.doctor_profile.id, skill_id=skill.id, proficiency_level=body.proficiency_level, added_by=current_user.id))

    log_audit(db, current_user, "ADD_DOCTOR_SKILL", "user", str(u.id), skill.name)
    db.commit()
    db.refresh(u)
    return _serialize_doctor(u, db)


@router.delete("/doctors/{doctor_id}/skills/{skill_id}")
def remove_doctor_skill(
    doctor_id: int,
    skill_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    u = db.query(User).filter(User.id == doctor_id, User.role == "doctor").first()
    if not u or not u.doctor_profile:
        raise HTTPException(status_code=404, detail="Doctor profile not found")

    link = (
        db.query(DoctorSkillMap)
        .filter(DoctorSkillMap.doctor_profile_id == u.doctor_profile.id, DoctorSkillMap.skill_id == skill_id)
        .first()
    )
    if not link:
        raise HTTPException(status_code=404, detail="Skill not assigned to this doctor")
    db.delete(link)
    log_audit(db, current_user, "REMOVE_DOCTOR_SKILL", "user", str(u.id), f"skill_id={skill_id}")
    db.commit()
    db.refresh(u)
    return _serialize_doctor(u, db)
