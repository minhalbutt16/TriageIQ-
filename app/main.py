import asyncio
import os
import random
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Optional
from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from app.auth import verify_ws_token
from app.database import Base, SessionLocal, engine, ensure_schema_columns
from app import models  # noqa: F401
from app.models import Visit
from app.routers import (
    admin_hospital_routes,
    alert_routes,
    auth_routes,
    discharge_routes,
    governance_routes,
    lab_transfer_routes,
    qr_clinical_routes,
    reception_routes,
    scan_routes,
    stats_routes,
    treatment_routes,
)
from app.seed import seed_initial_data
from app.ws import manager


@asynccontextmanager
async def lifespan(app: FastAPI):
    os.makedirs(os.path.join("static", "uploads", "scans"), exist_ok=True)
    Base.metadata.create_all(bind=engine)
    ensure_schema_columns()
    db = SessionLocal()
    try:
        seed_initial_data(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title="TriageIQ - Smart Hospital Workflow System",
    description="End-to-End AI-Assisted Hospital Workflow API",
    version="2.0.0",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory="static"), name="static")

app.include_router(auth_routes.router)
app.include_router(admin_hospital_routes.router)
app.include_router(governance_routes.router)
app.include_router(qr_clinical_routes.router)
app.include_router(stats_routes.router)
app.include_router(reception_routes.router)
app.include_router(scan_routes.router)
app.include_router(lab_transfer_routes.router)
app.include_router(alert_routes.router)
app.include_router(treatment_routes.router)
app.include_router(discharge_routes.router)


@app.websocket("/ws/hospital")
async def hospital_websocket(websocket: WebSocket, token: Optional[str] = Query(default=None)):
    db = SessionLocal()
    try:
        user = verify_ws_token(token, db)
    finally:
        db.close()
    if not user:
        await websocket.close(code=4401)
        return

    await manager.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)


@app.websocket("/ws/monitor/{visit_id}")
async def bedside_iot_stream(
    websocket: WebSocket,
    visit_id: int,
    token: Optional[str] = Query(default=None),
):
    db = SessionLocal()
    try:
        user = verify_ws_token(token, db)
        if not user:
            await websocket.close(code=4401)
            return
        visit = db.query(Visit).filter(Visit.id == visit_id).first()
        latest = visit.vitals[-1] if (visit and visit.vitals) else None
        base_hr = latest.heart_rate if latest else 78
        base_sbp = latest.systolic_bp if latest else 120
        base_dbp = latest.diastolic_bp if latest else 80
        base_spo2 = latest.spo2 if latest else 98
        base_temp = latest.temperature if latest else 98.6
    finally:
        db.close()

    await websocket.accept()
    try:
        while True:
            reading = {
                "heart_rate": max(40, min(180, base_hr + random.randint(-3, 3))),
                "systolic_bp": max(65, min(210, base_sbp + random.randint(-3, 3))),
                "diastolic_bp": max(40, min(120, base_dbp + random.randint(-2, 2))),
                "spo2": max(70, min(100, base_spo2 + random.randint(-1, 1))),
                "temperature": round(base_temp + random.uniform(-0.1, 0.1), 1),
                "timestamp": datetime.now().strftime("%H:%M:%S"),
            }
            await websocket.send_json(reading)
            await asyncio.sleep(2)
    except WebSocketDisconnect:
        pass


@app.get("/api/health")
def health_check():
    return {"system": "TriageIQ", "status": "Running", "version": "2.0.0"}


@app.get("/manifest.json")
def serve_manifest():
    return FileResponse("static/manifest.json", media_type="application/manifest+json")


@app.get("/sw.js")
def serve_service_worker():
    return FileResponse("static/sw.js", media_type="application/javascript")


@app.get("/")
def serve_login():
    return FileResponse("static/index.html")


@app.get("/reception")
def serve_reception():
    return FileResponse("static/reception.html")


@app.get("/scan-room")
def serve_scan_room():
    return FileResponse("static/scan_room.html")


@app.get("/lab")
def serve_lab():
    return FileResponse("static/lab.html")


@app.get("/departments")
def serve_departments():
    return FileResponse("static/departments.html")


@app.get("/alerts")
def serve_alerts():
    return FileResponse("static/alerts.html")


@app.get("/doctor")
def serve_doctor():
    return FileResponse("static/doctor.html")


@app.get("/monitor")
def serve_monitor():
    return FileResponse("static/monitor.html")


@app.get("/discharge")
def serve_discharge():
    return FileResponse("static/discharge.html")


@app.get("/admin")
def serve_admin():
    return FileResponse("static/admin.html")


@app.get("/statistics")
def serve_statistics():
    return FileResponse("static/statistics.html")


@app.get("/appointments")
def serve_appointments():
    return FileResponse("static/appointments.html")


@app.get("/patients")
def serve_patients():
    return FileResponse("static/patients.html")


@app.get("/doctors")
def serve_doctors():
    return FileResponse("static/doctors.html")


@app.get("/qr-scan")
def serve_qr_scan():
    return FileResponse("static/qr_scan.html")


@app.get("/admin/users")
def serve_admin_users():
    return FileResponse("static/admin_users.html")


@app.get("/admin/governance")
def serve_admin_governance():
    return FileResponse("static/admin_governance.html")


@app.get("/settings")
def serve_settings():
    return FileResponse("static/settings.html")
