import asyncio
import inspect
import io
import os
import unittest
from unittest.mock import patch
from fastapi import HTTPException, UploadFile
from PIL import Image
from pydantic import ValidationError
from starlette.requests import Request

# Configure isolated test DB inside workspace before importing app
TEST_DIR = os.path.dirname(os.path.abspath(__file__))
TEST_DB = os.path.join(TEST_DIR, ".test_triageiq.db")
if os.path.exists(TEST_DB):
    os.remove(TEST_DB)

os.environ["APP_ENV"] = "development"
os.environ["TRIAGEIQ_SECRET_KEY"] = "test-secret-key-for-triageiq-suite"
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB}"

from app.auth import create_access_token, require_roles, verify_ws_token  # noqa: E402
from app.database import Base, SessionLocal, engine, ensure_schema_columns  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Bed, User  # noqa: E402
from app.routers.alert_routes import (  # noqa: E402
    AlertResponseRequest,
    dispatch_doctor_alert,
    get_doctor_alerts_inbox,
    respond_to_alert,
)
from app.routers.auth_routes import (  # noqa: E402
    DoctorStatusUpdate,
    LoginRequest,
    login,
    update_doctor_status,
)
from app.routers.discharge_routes import (  # noqa: E402
    DischargeRequest,
    discharge_patient,
    generate_discharge_pdf,
)
from app.routers.lab_transfer_routes import CompleteSupportRequest, complete_support_request  # noqa: E402
from app.routers.reception_routes import (  # noqa: E402
    RegisterPatientRequest,
    RevisitRequest,
    UpdatePatientGuardianRequest,
    UrgentBypassRequest,
    create_repeat_visit,
    get_qr_code,
    register_patient,
    search_existing_patients,
    update_patient_guardian,
    urgent_bypass,
)
from app.routers.scan_routes import (  # noqa: E402
    AssessVitalsRequest,
    SupportServiceRequest,
    assess_patient_vitals,
    create_support_request,
    mark_ready_for_transfer,
    upload_scan_image,
)
from app.routers.treatment_routes import (  # noqa: E402
    AddTreatmentNoteRequest,
    add_treatment_note,
    list_active_bedside_monitors,
)
from app.seed import seed_initial_data  # noqa: E402


def _run(val):
    if inspect.iscoroutine(val):
        try:
            while True:
                val.send(None)
        except StopIteration as e:
            return e.value
    return val


def _fake_request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/auth/login",
            "headers": [],
            "client": ("127.0.0.1", 50000),
        }
    )


class TriageIQEndToEndTests(unittest.TestCase):
    uploaded_files: list[str] = []

    @classmethod
    def setUpClass(cls):
        Base.metadata.create_all(bind=engine)
        ensure_schema_columns()
        db = SessionLocal()
        try:
            seed_initial_data(db)
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()
        if os.path.exists(TEST_DB):
            try:
                os.remove(TEST_DB)
            except OSError:
                pass
        for rel_path in cls.uploaded_files:
            full = os.path.join(os.path.dirname(TEST_DIR), rel_path.lstrip("/"))
            if os.path.exists(full):
                try:
                    os.remove(full)
                except OSError:
                    pass

    def setUp(self):
        self.db = SessionLocal()

    def tearDown(self):
        self.db.close()

    def _user(self, username: str) -> User:
        return self.db.query(User).filter(User.username == username).first()

    def test_01_auth_rbac_and_security_controls(self):
        res = login(LoginRequest(username="kiosk1", password="1234"), _fake_request(), self.db)
        self.assertEqual(res["user"]["role"], "kiosk")
        token = res["access_token"]
        self.assertIsNotNone(verify_ws_token(token, self.db))
        self.assertIsNone(verify_ws_token("invalid.jwt.token", self.db))

        # Kiosk can view read-only monitor, but cannot write treatment notes
        kiosk = self._user("kiosk1")
        self.assertIsInstance(list_active_bedside_monitors(self.db, kiosk), list)
        with self.assertRaises(HTTPException) as ctx:
            require_roles("doctor")(kiosk)
        self.assertEqual(ctx.exception.status_code, 403)

        # Doctor cannot modify another doctor's status
        icu_doc = self._user("dr_icu1")
        ot_doc = self._user("dr_ot1")
        with self.assertRaises(HTTPException) as ctx2:
            update_doctor_status(ot_doc.id, DoctorStatusUpdate(status="busy"), self.db, icu_doc)
        self.assertEqual(ctx2.exception.status_code, 403)

    def test_02_unconscious_and_no_guardian_auto_qr(self):
        rec = self._user("reception1")
        bypass = _run(
            urgent_bypass(
                UrgentBypassRequest(arrival_mode="1122 Ambulance", bypass_reason="Unconscious Patient"),
                self.db,
                rec,
            )
        )
        self.assertTrue(bypass["is_urgent_bypass"])
        self.assertEqual(bypass["bypass_reason"], "Unconscious Patient")
        self.assertEqual(bypass["stage"], "in_scan_room")
        self.assertTrue(bypass["temp_token"].startswith("TMP-"))

        qr_resp = get_qr_code(bypass["temp_token"])
        self.assertEqual(qr_resp.media_type, "image/png")

        upd = update_patient_guardian(
            bypass["patient_id"],
            UpdatePatientGuardianRequest(
                full_name="Bilal Ahmad",
                age=42,
                cnic="34501-9988776-1",
                guardian_name="Tariq Ahmad",
            ),
            self.db,
            rec,
        )
        self.assertEqual(upd["temp_token"], bypass["temp_token"])

    def test_03_vitals_boundary_validation(self):
        with self.assertRaises(ValidationError):
            AssessVitalsRequest(
                heart_rate=80,
                systolic_bp=70,
                diastolic_bp=90,  # invalid: systolic <= diastolic
                spo2=105,  # invalid: > 100
                temperature=98.6,
                pain_score=2,
                consciousness="Alert",
                trauma_or_surgery_needed=False,
            )

    def test_04_full_end_to_end_workflow_and_pdf(self):
        rec = self._user("reception1")
        scan = self._user("scan1")
        lab = self._user("lab1")
        icu_doc = self._user("dr_icu1")
        ot_doc = self._user("dr_ot1")

        # 1. Register patient
        reg = register_patient(
            RegisterPatientRequest(
                full_name="Ayesha Siddiqui",
                age=55,
                cnic="34501-1122334-2",
                chief_complaint="Severe dyspnea",
            ),
            self.db,
            rec,
        )
        visit_id = reg["visit_id"]
        patient_id = reg["patient_id"]

        # 2. Upload scan image
        img_buf = io.BytesIO()
        Image.new("RGB", (64, 64), "black").save(img_buf, format="PNG")
        img_buf.seek(0)
        upload = UploadFile(filename="xray.png", file=img_buf)

        async def _async_read():
            return img_buf.getvalue()

        upload.read = _async_read
        upload_res = _run(upload_scan_image(visit_id, upload, self.db, scan))
        self.assertTrue(upload_res["scan_image_path"].startswith("/static/uploads/scans/"))
        self.__class__.uploaded_files.append(upload_res["scan_image_path"])

        # 3. Assess critical vitals -> Serious -> stabilizing
        ass = _run(
            assess_patient_vitals(
                visit_id,
                AssessVitalsRequest(
                    heart_rate=140,
                    systolic_bp=80,
                    diastolic_bp=50,
                    spo2=84,
                    temperature=103.0,
                    pain_score=8,
                    consciousness="Drowsy",
                    trauma_or_surgery_needed=False,
                    scan_image_note=upload_res["suggested_note"],
                    scan_image_path=upload_res["scan_image_path"],
                ),
                self.db,
                scan,
            )
        )
        self.assertEqual(ass["ai_verdict"]["severity"], "Serious")
        self.assertEqual(ass["visit"]["stage"], "stabilizing")

        # 4. Pharmacy (non-blocking) + Lab (blocking until complete)
        _run(
            create_support_request(
                visit_id,
                SupportServiceRequest(service_type="Pharmacy", details="IV Saline + Oxygen"),
                self.db,
                scan,
            )
        )
        lab_visit = _run(
            create_support_request(
                visit_id,
                SupportServiceRequest(service_type="Lab", details="ABG + Troponin-I"),
                self.db,
                scan,
            )
        )
        with self.assertRaises(HTTPException) as block_ctx:
            mark_ready_for_transfer(visit_id, self.db, scan)
        self.assertEqual(block_ctx.exception.status_code, 400)

        lab_req_id = next(sr["id"] for sr in lab_visit["support_requests"] if sr["service_type"] == "Lab")
        lab_done = _run(
            complete_support_request(
                lab_req_id,
                CompleteSupportRequest(result_notes="Severe metabolic acidosis", critical_finding=True),
                self.db,
                lab,
            )
        )
        self.assertTrue(lab_done["auto_routed"])
        self.assertEqual(lab_done["routed_department"], "ICU")
        self.assertEqual(lab_done["visit_stage"], "transferred")

        # 5. Dispatch alert -> ICU doctor responds -> MRN & Bed assigned
        with patch("app.routers.alert_routes.asyncio.create_task", side_effect=lambda c: c.close()):
            disp = _run(dispatch_doctor_alert(visit_id, self.db, lab))
        self.assertFalse(disp["is_backup"])

        inbox = get_doctor_alerts_inbox(self.db, icu_doc)
        alert_id = next(a["alert_id"] for a in inbox if a["visit_id"] == visit_id and a["status"] == "pending")

        # Wrong doctor cannot accept
        with self.assertRaises(HTTPException) as wrong_ctx:
            _run(respond_to_alert(alert_id, AlertResponseRequest(action="accept"), self.db, ot_doc))
        self.assertEqual(wrong_ctx.exception.status_code, 403)

        acc = _run(respond_to_alert(alert_id, AlertResponseRequest(action="accept"), self.db, icu_doc))
        self.assertTrue(acc["mrn"].startswith("TIQ-2026-"))
        self.assertTrue(acc["bed_code"].startswith("ICU-"))

        # 6. Doctor adds treatment note
        note_res = _run(
            add_treatment_note(
                visit_id,
                AddTreatmentNoteRequest(note_type="Medication", content="Start Norepinephrine drip"),
                self.db,
                icu_doc,
            )
        )
        self.assertEqual(len(note_res["treatment_notes"]), 1)

        # 7. Discharge frees bed & exports valid PDF
        dis = _run(
            discharge_patient(
                visit_id,
                DischargeRequest(discharge_summary="Stabilized and discharged."),
                self.db,
                rec,
            )
        )
        self.assertEqual(dis["stage"], "discharged")
        freed_bed = self.db.query(Bed).filter(Bed.bed_code == acc["bed_code"]).first()
        self.assertFalse(freed_bed.is_occupied)

        pdf_resp = generate_discharge_pdf(visit_id, self.db, rec)
        self.assertEqual(pdf_resp.media_type, "application/pdf")

        # 8. Post-discharge note edit is locked
        with self.assertRaises(HTTPException) as lock_ctx:
            _run(
                add_treatment_note(
                    visit_id,
                    AddTreatmentNoteRequest(note_type="Progress", content="Late edit"),
                    self.db,
                    icu_doc,
                )
            )
        self.assertEqual(lock_ctx.exception.status_code, 400)

        # 9. Repeat-visit CNIC search reuses MRN & audit logs exist
        matches = search_existing_patients("34501-1122334-2", self.db, rec)
        self.assertTrue(any(m["mrn"] == acc["mrn"] for m in matches))

        revisit = create_repeat_visit(
            patient_id,
            RevisitRequest(arrival_mode="Walk-in", chief_complaint="Follow-up"),
            self.db,
            rec,
        )
        self.assertEqual(revisit["mrn"], acc["mrn"])
        self.assertGreater(self.db.query(AuditLog).count(), 0)

    def test_05_routes_and_pwa_assets_registered(self):
        top_paths = {getattr(route, "path", None) for route in app.routes}
        for required in ("/manifest.json", "/sw.js", "/ws/hospital", "/ws/monitor/{visit_id}"):
            self.assertIn(required, top_paths)

        openapi_paths = set(app.openapi()["paths"].keys())
        for api_path in (
            "/api/audit/logs",
            "/api/reception/patients/search",
            "/api/reception/visits/revisit/{patient_id}",
            "/api/scan/visits/{visit_id}/upload-scan",
        ):
            self.assertIn(api_path, openapi_paths)

        base = os.path.dirname(TEST_DIR)
        self.assertTrue(os.path.exists(os.path.join(base, "static", "manifest.json")))
        self.assertTrue(os.path.exists(os.path.join(base, "static", "sw.js")))
        self.assertTrue(os.path.exists(os.path.join(base, "static", "alarm.js")))


if __name__ == "__main__":
    unittest.main()
