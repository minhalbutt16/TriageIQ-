import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.orm import declarative_base, sessionmaker

load_dotenv()

SQLALCHEMY_DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./triageiq.db")

connect_args = {"check_same_thread": False} if SQLALCHEMY_DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(SQLALCHEMY_DATABASE_URL, connect_args=connect_args)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def ensure_schema_columns():
    """Safely add new columns to existing SQLite tables without losing data."""
    if not SQLALCHEMY_DATABASE_URL.startswith("sqlite"):
        return

    migrations = {
        "hospitals": [
            ("opd_beds_count", "INTEGER DEFAULT 4"),
            ("ot_beds_count", "INTEGER DEFAULT 3"),
            ("icu_beds_count", "INTEGER DEFAULT 4"),
            ("ventilators_count", "INTEGER DEFAULT 4"),
            ("ambulances_count", "INTEGER DEFAULT 2"),
            ("scan_rooms_count", "INTEGER DEFAULT 2"),
            ("pharmacy_units_count", "INTEGER DEFAULT 1"),
            ("blood_bank_units_count", "INTEGER DEFAULT 1"),
            ("image_url", "VARCHAR"),
        ],
        "users": [
            ("email", "VARCHAR"),
            ("phone", "VARCHAR"),
            ("hospital_id", "INTEGER"),
            ("is_active", "BOOLEAN DEFAULT 1"),
            ("must_change_password", "BOOLEAN DEFAULT 0"),
            ("failed_login_attempts", "INTEGER DEFAULT 0"),
            ("locked_until", "DATETIME"),
            ("created_by", "INTEGER"),
            ("created_at", "DATETIME"),
        ],
        "patients": [
            ("primary_hospital_id", "INTEGER"),
            ("cnic", "VARCHAR"),
            ("patient_phone", "VARCHAR"),
            ("bypass_reason", "VARCHAR"),
            ("allergies_summary", "TEXT"),
            ("chronic_diseases", "TEXT"),
            ("emergency_contact_name", "VARCHAR"),
            ("emergency_contact_phone", "VARCHAR"),
        ],
        "beds": [
            ("hospital_id", "INTEGER"),
        ],
        "visits": [
            ("hospital_id", "INTEGER"),
            ("bed_warning", "VARCHAR"),
            ("patient_status", "VARCHAR DEFAULT 'Registered'"),
            ("status_reason", "TEXT"),
            ("status_changed_by", "INTEGER"),
            ("deceased_at", "DATETIME"),
        ],
        "vitals_scans": [
            ("scan_image_path", "VARCHAR"),
        ],
        "audit_logs": [
            ("hospital_id", "INTEGER"),
            ("reason", "TEXT"),
            ("before_snapshot", "TEXT"),
            ("after_snapshot", "TEXT"),
            ("ip_address", "VARCHAR"),
        ],
    }

    with engine.begin() as conn:
        for table_name, columns in migrations.items():
            existing = {
                row[1]
                for row in conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
            }
            if not existing:
                continue
            for col_name, col_type in columns:
                if col_name not in existing:
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type}"))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
