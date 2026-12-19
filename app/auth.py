import hashlib
import hmac
import json
import os
import re
import secrets
import string
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
import jwt
from dotenv import load_dotenv
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import AuditLog, User

load_dotenv()

APP_ENV = os.getenv("APP_ENV", "development").lower()
_env_secret = os.getenv("TRIAGEIQ_SECRET_KEY", "").strip()
if APP_ENV == "production" and not _env_secret:
    raise RuntimeError("TRIAGEIQ_SECRET_KEY environment variable must be set in production")

SECRET_KEY = _env_secret or "triageiq-dev-secret-key-narowal-project"
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = int(os.getenv("ACCESS_TOKEN_EXPIRE_HOURS", "12"))

security = HTTPBearer()


def validate_password_strength(password: str) -> None:
    """Enforce 8-64 chars with uppercase, lowercase, digit, and special character."""
    if not password or len(password) < 8 or len(password) > 64:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Password must be between 8 and 64 characters long.",
        )
    if not re.search(r"[A-Z]", password):
        raise HTTPException(status_code=422, detail="Password must include at least one uppercase letter.")
    if not re.search(r"[a-z]", password):
        raise HTTPException(status_code=422, detail="Password must include at least one lowercase letter.")
    if not re.search(r"\d", password):
        raise HTTPException(status_code=422, detail="Password must include at least one number.")
    if not re.search(r"[^A-Za-z0-9]", password):
        raise HTTPException(status_code=422, detail="Password must include at least one special character.")


def generate_strong_temp_password(length: int = 12) -> str:
    upper = secrets.choice(string.ascii_uppercase)
    lower = secrets.choice(string.ascii_lowercase)
    digit = secrets.choice(string.digits)
    special = secrets.choice("!@#$%&*?")
    pool = string.ascii_letters + string.digits + "!@#$%&*?"
    rest = [secrets.choice(pool) for _ in range(max(length - 4, 4))]
    chars = [upper, lower, digit, special] + rest
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    hashed = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000
    ).hex()
    return f"{salt}${hashed}"


def verify_password(plain_password: str, stored_hash: str) -> bool:
    try:
        salt, hashed = stored_hash.split("$")
        check = hashlib.pbkdf2_hmac(
            "sha256", plain_password.encode("utf-8"), salt.encode("utf-8"), 100_000
        ).hex()
        return hmac.compare_digest(hashed, check)
    except ValueError:
        return False


def create_access_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def verify_ws_token(token: Optional[str], db: Session) -> Optional[User]:
    if not token:
        return None
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username = payload.get("sub")
        if not username:
            return None
        user = db.query(User).filter(User.username == username).first()
        if not user or user.is_active is False:
            return None
        return user
    except jwt.PyJWTError:
        return None


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db),
) -> User:
    token = credentials.credentials
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired login token",
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise credentials_exception
    except jwt.PyJWTError:
        raise credentials_exception

    user = db.query(User).filter(User.username == username).first()
    if user is None:
        raise credentials_exception
    if user.is_active is False:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account has been deactivated by an administrator.",
        )
    return user


def require_roles(*allowed_roles: str):
    def role_checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles and current_user.role != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied. Allowed roles: {', '.join(allowed_roles)}",
            )
        return current_user

    return role_checker


def _serialize_snapshot(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, str):
        return val
    return json.dumps(val, default=str)


def log_audit(
    db: Session,
    user: Optional[User],
    action: str,
    target_type: Optional[str] = None,
    target_id: Optional[str] = None,
    details: Optional[str] = None,
    hospital_id: Optional[int] = None,
    reason: Optional[str] = None,
    before_snapshot: Any = None,
    after_snapshot: Any = None,
    ip_address: Optional[str] = None,
) -> None:
    entry = AuditLog(
        hospital_id=hospital_id or (user.hospital_id if user else None),
        user_id=user.id if user else None,
        username=user.username if user else "system",
        role=user.role if user else "system",
        action=action,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        reason=reason,
        before_snapshot=_serialize_snapshot(before_snapshot),
        after_snapshot=_serialize_snapshot(after_snapshot),
        ip_address=ip_address,
        details=details,
    )
    db.add(entry)
