import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session
from app.auth import (
    APP_ENV,
    create_access_token,
    generate_strong_temp_password,
    get_current_user,
    hash_password,
    log_audit,
    require_roles,
    validate_password_strength,
    verify_password,
)
from app.database import get_db
from app.models import AuditLog, Bed, PasswordResetToken, User

router = APIRouter(prefix="/api", tags=["Authentication & Hospital Setup"])

MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 15


class LoginRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class PasswordResetRequestBody(BaseModel):
    username_or_email: str
    reset_type: str = "admin_approved"  # admin_approved or email


class PasswordResetApproveBody(BaseModel):
    reset_id: int
    custom_temp_password: Optional[str] = None


class DoctorStatusUpdate(BaseModel):
    status: str  # available, in_ot, busy, off_duty


@router.get("/auth/config")
def get_auth_config():
    return {
        "app_env": APP_ENV,
        "demo_mode": APP_ENV != "production",
    }


@router.post("/auth/login")
def login(data: LoginRequest, request: Request, db: Session = Depends(get_db)):
    client_ip = request.client.host if request.client else "unknown"
    username_clean = data.username.strip()
    user = db.query(User).filter(User.username == username_clean).first()

    if user and user.locked_until and user.locked_until > datetime.now():
        remaining = int((user.locked_until - datetime.now()).total_seconds() // 60) + 1
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail=f"Account locked due to repeated failed attempts. Try again in {remaining} minute(s) or contact Admin.",
        )

    if not user or not verify_password(data.password, user.password_hash):
        if user:
            user.failed_login_attempts = (user.failed_login_attempts or 0) + 1
            if user.failed_login_attempts >= MAX_FAILED_ATTEMPTS:
                user.locked_until = datetime.now() + timedelta(minutes=LOCKOUT_MINUTES)
                log_audit(db, user, "ACCOUNT_LOCKED", "user", str(user.id), f"IP={client_ip}", ip_address=client_ip)
            db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    if user.is_active is False:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is deactivated. Contact Hospital Admin.",
        )

    user.failed_login_attempts = 0
    user.locked_until = None
    token = create_access_token({"sub": user.username, "role": user.role, "user_id": user.id})
    log_audit(db, user, "LOGIN", "user", str(user.id), f"Logged in from {client_ip}", ip_address=client_ip)
    db.commit()

    return {
        "access_token": token,
        "token_type": "bearer",
        "must_change_password": bool(user.must_change_password),
        "user": {
            "id": user.id,
            "username": user.username,
            "full_name": user.full_name,
            "email": user.email,
            "role": user.role,
            "hospital_id": user.hospital_id,
            "department": user.department,
            "specialty": user.specialty,
            "status": user.status,
            "is_backup": user.is_backup,
            "must_change_password": bool(user.must_change_password),
        },
    }


@router.post("/auth/change-password")
def change_password(
    body: ChangePasswordRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not verify_password(body.current_password, current_user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    if body.current_password == body.new_password:
        raise HTTPException(status_code=400, detail="New password must be different from current password")

    validate_password_strength(body.new_password)
    current_user.password_hash = hash_password(body.new_password)
    current_user.must_change_password = False
    log_audit(db, current_user, "CHANGE_PASSWORD", "user", str(current_user.id), "Password updated")
    db.commit()
    return {"message": "Password changed successfully."}


@router.post("/auth/password-reset/request")
def request_password_reset(body: PasswordResetRequestBody, db: Session = Depends(get_db)):
    ident = body.username_or_email.strip()
    user = db.query(User).filter((User.username == ident) | (User.email == ident)).first()
    if not user:
        return {"message": "If an account matches, a password reset request has been logged for Admin approval."}

    raw_token = secrets.token_urlsafe(24)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    req = PasswordResetToken(
        user_id=user.id,
        token_hash=token_hash,
        reset_type=body.reset_type if body.reset_type in {"email", "admin_approved"} else "admin_approved",
        status="pending",
        expires_at=datetime.now() + timedelta(hours=2),
    )
    db.add(req)
    log_audit(db, user, "PASSWORD_RESET_REQUEST", "user", str(user.id), f"type={req.reset_type}")
    db.commit()
    return {"message": "Password reset request submitted for Admin approval.", "request_id": req.id}


@router.get("/auth/password-reset/requests")
def list_password_reset_requests(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    reqs = db.query(PasswordResetToken).order_by(PasswordResetToken.id.desc()).limit(50).all()
    res = []
    for r in reqs:
        u = db.query(User).filter(User.id == r.user_id).first()
        res.append({
            "id": r.id,
            "user_id": r.user_id,
            "username": u.username if u else "unknown",
            "full_name": u.full_name if u else "Unknown",
            "reset_type": r.reset_type,
            "status": r.status,
            "created_at": r.created_at.strftime("%Y-%m-%d %H:%M"),
        })
    return res


@router.post("/auth/password-reset/approve")
def approve_password_reset(
    body: PasswordResetApproveBody,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    req = db.query(PasswordResetToken).filter(PasswordResetToken.id == body.reset_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Password reset request not found")
    if req.status != "pending":
        raise HTTPException(status_code=400, detail=f"Request is already '{req.status}'")

    user = db.query(User).filter(User.id == req.user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    temp_pw = body.custom_temp_password or generate_strong_temp_password()
    validate_password_strength(temp_pw)

    user.password_hash = hash_password(temp_pw)
    user.must_change_password = True
    user.failed_login_attempts = 0
    user.locked_until = None
    req.status = "approved"
    req.approved_by = current_user.id
    req.used_at = datetime.now()

    log_audit(db, current_user, "APPROVE_PASSWORD_RESET", "user", str(user.id), f"Approved reset #{req.id}")
    db.commit()
    return {
        "message": f"Temporary password generated for {user.username}. User must change it on next login.",
        "username": user.username,
        "temporary_password": temp_pw,
    }


@router.get("/auth/me")
def get_my_profile(current_user: User = Depends(get_current_user)):
    return {
        "id": current_user.id,
        "username": current_user.username,
        "full_name": current_user.full_name,
        "email": current_user.email,
        "phone": current_user.phone,
        "role": current_user.role,
        "hospital_id": current_user.hospital_id,
        "department": current_user.department,
        "specialty": current_user.specialty,
        "status": current_user.status,
        "is_backup": current_user.is_backup,
        "must_change_password": bool(current_user.must_change_password),
    }


@router.get("/hospital/doctors")
def list_doctors(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    doctors = db.query(User).filter(User.role == "doctor", User.is_active == True).all()  # noqa: E712
    return [
        {
            "id": d.id,
            "username": d.username,
            "full_name": d.full_name,
            "hospital_id": d.hospital_id,
            "department": d.department,
            "specialty": d.specialty,
            "status": d.status,
            "is_backup": d.is_backup,
        }
        for d in doctors
    ]


@router.patch("/hospital/doctors/{doctor_id}/status")
def update_doctor_status(
    doctor_id: int,
    body: DoctorStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin" and current_user.id != doctor_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the doctor themselves or an admin can update availability status.",
        )

    allowed = {"available", "in_ot", "busy", "off_duty"}
    if body.status not in allowed:
        raise HTTPException(status_code=400, detail=f"Status must be one of {allowed}")

    doctor = db.query(User).filter(User.id == doctor_id, User.role == "doctor").first()
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor not found")

    old_status = doctor.status
    doctor.status = body.status
    log_audit(
        db,
        current_user,
        "UPDATE_DOCTOR_STATUS",
        "user",
        str(doctor.id),
        f"{old_status} -> {body.status}",
    )
    db.commit()
    return {"message": f"{doctor.full_name} status updated to '{doctor.status}'"}


@router.get("/hospital/beds")
def list_beds(
    hospital_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    q = db.query(Bed)
    if hospital_id is not None:
        q = q.filter(Bed.hospital_id == hospital_id)
    beds = q.order_by(Bed.id.asc()).all()
    return [
        {
            "id": b.id,
            "hospital_id": b.hospital_id,
            "bed_code": b.bed_code,
            "department": b.department,
            "is_occupied": b.is_occupied,
        }
        for b in beds
    ]


@router.get("/audit/logs")
def list_audit_logs(
    limit: int = 100,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
):
    logs = db.query(AuditLog).order_by(AuditLog.id.desc()).limit(min(limit, 500)).all()
    return [
        {
            "id": l.id,
            "hospital_id": l.hospital_id,
            "username": l.username,
            "role": l.role,
            "action": l.action,
            "target_type": l.target_type,
            "target_id": l.target_id,
            "reason": l.reason,
            "before_snapshot": l.before_snapshot,
            "after_snapshot": l.after_snapshot,
            "details": l.details,
            "created_at": l.created_at.strftime("%Y-%m-%d %H:%M:%S"),
        }
        for l in logs
    ]
