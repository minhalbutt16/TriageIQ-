import base64
import io
import os
import secrets
from typing import Literal, Optional
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from PIL import Image
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session
from app.auth import log_audit, require_roles
from app.database import get_db
from app.models import SupportRequest, User, Visit, VitalScan
from app.ws import manager
from ml.predictor import predict_severity

router = APIRouter(prefix="/api/scan", tags=["Steps 2 & 3: Scan Room & Stabilization"])

UPLOAD_DIR = os.path.join("static", "uploads", "scans")
MAX_IMAGE_BYTES = 10 * 1024 * 1024
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


class AssessVitalsRequest(BaseModel):
    heart_rate: int = Field(..., ge=20, le=250)
    systolic_bp: int = Field(..., ge=40, le=300)
    diastolic_bp: int = Field(..., ge=20, le=200)
    spo2: int = Field(..., ge=30, le=100)
    temperature: float = Field(..., ge=85.0, le=112.0)
    pain_score: int = Field(1, ge=1, le=10)
    consciousness: Literal["Alert", "Drowsy", "Unconscious"] = "Alert"
    trauma_or_surgery_needed: bool = False
    scan_image_note: Optional[str] = None
    scan_image_path: Optional[str] = None

    @model_validator(mode="after")
    def validate_bp_order(self):
        if self.systolic_bp <= self.diastolic_bp:
            raise ValueError("Systolic BP must be greater than Diastolic BP")
        return self


class SupportServiceRequest(BaseModel):
    service_type: Literal["Lab", "Blood Bank", "Pharmacy"]
    details: str = Field(..., min_length=1, max_length=500)


def _analyze_scan_image_optional_gemini(img_bytes: bytes, mime_type: str, width: int, height: int) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if api_key:
        try:
            from google import genai  # type: ignore

            client = genai.Client(api_key=api_key)
            b64_data = base64.b64encode(img_bytes).decode("ascii")
            interaction = client.interactions.create(
                model="gemini-4-hydrogen",
                input=[
                    {
                        "type": "text",
                        "text": (
                            "Provide a concise 1-2 sentence clinical triage observation of this medical scan image "
                            "for emergency Scan Room staff. Note that this is decision-support only."
                        ),
                    },
                    {"type": "image", "data": b64_data, "mime_type": mime_type},
                ],
                store=False,
            )
            if interaction.output_text:
                return interaction.output_text.strip()
        except Exception:
            pass
    return f"Diagnostic scan uploaded ({width}x{height}px, {mime_type}) — Ready for clinician & AI triage review."


def _serialize_scan_visit(v: Visit) -> dict:
    p = v.patient
    latest_vital = v.vitals[-1] if v.vitals else None
    return {
        "visit_id": v.id,
        "patient_id": p.id,
        "temp_token": p.temp_token,
        "mrn": p.mrn,
        "full_name": p.full_name,
        "age": p.age or 35,
        "age_verified": p.age is not None,
        "gender": p.gender,
        "arrival_mode": p.arrival_mode,
        "is_urgent_bypass": p.is_urgent_bypass,
        "bypass_reason": p.bypass_reason,
        "chief_complaint": v.chief_complaint,
        "stage": v.stage,
        "ai_severity": v.ai_severity,
        "ai_confidence": v.ai_confidence,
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
    }


@router.get("/queue")
def get_scan_queue(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("scan_staff", "reception", "doctor")),
):
    active_stages = ["in_scan_room", "stabilizing", "report_pending", "report_ready"]
    visits = (
        db.query(Visit)
        .filter(Visit.stage.in_(active_stages))
        .order_by(Visit.id.desc())
        .all()
    )
    return [_serialize_scan_visit(v) for v in visits]


@router.post("/visits/{visit_id}/upload-scan")
async def upload_scan_image(
    visit_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("scan_staff", "doctor")),
):
    visit = db.query(Visit).filter(Visit.id == visit_id).first()
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")

    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise HTTPException(status_code=400, detail="Only PNG, JPG, JPEG, and WEBP scan images are supported")

    raw = await file.read()
    if len(raw) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=400, detail="Scan image exceeds 10 MB limit")

    try:
        img = Image.open(io.BytesIO(raw))
        width, height = img.size
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid or corrupted image file")

    os.makedirs(UPLOAD_DIR, exist_ok=True)
    filename = f"scan_v{visit_id}_{secrets.token_hex(4)}{ext}"
    rel_url = f"/static/uploads/scans/{filename}"
    with open(os.path.join(UPLOAD_DIR, filename), "wb") as f:
        f.write(raw)

    mime_type = file.content_type or "image/png"
    suggested_note = _analyze_scan_image_optional_gemini(raw, mime_type, width, height)
    log_audit(db, current_user, "UPLOAD_SCAN_IMAGE", "visit", str(visit_id), rel_url)
    db.commit()

    return {
        "scan_image_path": rel_url,
        "width": width,
        "height": height,
        "suggested_note": suggested_note,
    }


@router.post("/visits/{visit_id}/assess")
async def assess_patient_vitals(
    visit_id: int,
    body: AssessVitalsRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("scan_staff")),
):
    visit = db.query(Visit).filter(Visit.id == visit_id).first()
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")

    vital = VitalScan(
        visit_id=visit.id,
        heart_rate=body.heart_rate,
        systolic_bp=body.systolic_bp,
        diastolic_bp=body.diastolic_bp,
        spo2=body.spo2,
        temperature=body.temperature,
        pain_score=body.pain_score,
        consciousness=body.consciousness,
        trauma_or_surgery_needed=body.trauma_or_surgery_needed,
        scan_image_note=body.scan_image_note,
        scan_image_path=body.scan_image_path,
    )
    db.add(vital)

    ai_result = predict_severity(
        age=visit.patient.age or 35,
        heart_rate=body.heart_rate,
        systolic_bp=body.systolic_bp,
        diastolic_bp=body.diastolic_bp,
        spo2=body.spo2,
        temperature=body.temperature,
        pain_score=body.pain_score,
        consciousness=body.consciousness,
        trauma_or_surgery_needed=body.trauma_or_surgery_needed,
    )

    visit.ai_severity = ai_result["severity"]
    visit.ai_confidence = ai_result["confidence"]

    if ai_result["severity"] == "Serious":
        visit.stage = "stabilizing"
        await manager.broadcast({
            "type": "serious_case",
            "visit_id": visit.id,
            "temp_token": visit.patient.temp_token,
            "patient_name": visit.patient.full_name,
            "message": f"SERIOUS CASE: {visit.patient.full_name} ({visit.patient.temp_token}) — Immediate On-Site Stabilization started!",
        })
    else:
        visit.stage = "report_ready"

    log_audit(db, current_user, "AI_ASSESS_VITALS", "visit", str(visit.id), f"{ai_result['severity']} ({ai_result['confidence']}%)")
    db.commit()
    db.refresh(visit)

    return {
        "visit": _serialize_scan_visit(visit),
        "ai_verdict": ai_result,
    }


@router.post("/visits/{visit_id}/support-request")
async def create_support_request(
    visit_id: int,
    body: SupportServiceRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("scan_staff")),
):
    visit = db.query(Visit).filter(Visit.id == visit_id).first()
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")

    req = SupportRequest(
        visit_id=visit.id,
        service_type=body.service_type,
        details=body.details,
        status="pending",
    )
    db.add(req)

    if body.service_type in {"Lab", "Blood Bank"}:
        visit.stage = "report_pending"

    db.commit()
    db.refresh(visit)

    await manager.broadcast({
        "type": "support_request",
        "service_type": body.service_type,
        "visit_id": visit.id,
        "message": f"New {body.service_type} request for {visit.patient.temp_token}: {body.details}",
    })

    return _serialize_scan_visit(visit)


@router.post("/visits/{visit_id}/ready-without-lab")
def mark_ready_for_transfer(
    visit_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("scan_staff")),
):
    visit = db.query(Visit).filter(Visit.id == visit_id).first()
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")
    pending_labs = [
        sr for sr in visit.support_requests
        if sr.status == "pending" and sr.service_type in {"Lab", "Blood Bank"}
    ]
    if pending_labs:
        raise HTTPException(
            status_code=400,
            detail="Lab/Blood Bank reports are still pending. Complete them in the Lab Portal first.",
        )
    visit.stage = "report_ready"
    db.commit()
    db.refresh(visit)
    return _serialize_scan_visit(visit)
