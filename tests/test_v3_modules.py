import inspect
import os
import unittest
from fastapi import HTTPException

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
TEST_DB = os.path.join(TEST_DIR, ".test_v3_modules.db")
if os.path.exists(TEST_DB):
    os.remove(TEST_DB)

os.environ["APP_ENV"] = "development"
os.environ["TRIAGEIQ_SECRET_KEY"] = "test-secret-key-v3-modules-32bytes!"
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB}"

from app.auth import require_roles  # noqa: E402
from app.database import Base, SessionLocal, engine, ensure_schema_columns  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Bed, CrossHospitalAccessLog, Patient, TreatmentNote, User, Visit  # noqa: E402
from app.routers.admin_hospital_routes import (  # noqa: E402
    AdminCreateUserRequest,
    HospitalCreateRequest,
    HospitalResourcesUpdateRequest,
    admin_create_user,
    create_hospital,
    get_public_showcase,
    update_hospital_resources,
)
from app.routers.auth_routes import list_beds  # noqa: E402
from app.routers.discharge_routes import (  # noqa: E402
    DischargeHistoryFormRequest,
    DischargeRequest,
    _render_discharge_pdf_bytes,
    discharge_patient,
    generate_discharge_pdf,
    list_discharge_and_archived,
    submit_discharge_history_form,
)
from app.routers.governance_routes import (  # noqa: E402
    AdminEditHistoryRequest,
    AdminEditVisitRequest,
    AppointmentCreateRequest,
    AppointmentStatusUpdate,
    DataCorrectionCreate,
    DataCorrectionResolve,
    DeletionRequestCreate,
    DeletionReviewRequest,
    HistoryEntryCreate,
    VisitStatusUpdateRequest,
    add_patient_history_entry,
    admin_browse_records,
    admin_direct_delete_history,
    admin_direct_delete_patient,
    admin_direct_delete_visit,
    admin_direct_edit_history,
    admin_edit_visit_record,
    create_appointment,
    get_patient_history,
    resolve_data_correction,
    review_deletion_request,
    submit_data_correction_request,
    submit_deletion_request,
    update_appointment_status,
    update_visit_patient_status,
)
from app.routers.qr_clinical_routes import (  # noqa: E402
    AllergyCreateRequest,
    ConsentUpdateRequest,
    LabReportCreateRequest,
    MedicationItem,
    PrescriptionCreateRequest,
    QRGenerateRequest,
    QRScanRequest,
    add_lab_report,
    add_patient_allergy,
    create_prescription,
    generate_doctor_qr,
    get_doctor_public_qr_profile,
    list_qr_access_logs,
    revoke_qr_code,
    scan_qr_code,
    update_patient_consent,
)
from app.routers.reception_routes import RegisterPatientRequest, register_patient  # noqa: E402
from app.routers.stats_routes import get_hospital_statistics  # noqa: E402
from app.seed import seed_initial_data  # noqa: E402


def _run(val):
    if inspect.iscoroutine(val):
        try:
            while True:
                val.send(None)
        except StopIteration as e:
            return e.value
    return val


class Module234V3Tests(unittest.TestCase):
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

    def setUp(self):
        self.db = SessionLocal()

    def tearDown(self):
        self.db.close()

    def _user(self, username: str) -> User:
        return self.db.query(User).filter(User.username == username).first()

    def test_01_controlled_deletion_and_data_correction(self):
        admin = self._user("admin")
        rec = self._user("reception1")
        doc = self._user("dr_opd1")

        reg = register_patient(
            RegisterPatientRequest(full_name="Wrong Name", age=28, chief_complaint="Fever"),
            self.db,
            rec,
        )
        pid = reg["patient_id"]

        entry = add_patient_history_entry(
            pid,
            HistoryEntryCreate(entry_type="History", summary="Duplicate wrong entry"),
            self.db,
            doc,
        )

        # Reception blocked from direct delete
        with self.assertRaises(HTTPException) as ctx:
            require_roles("admin")(rec)
        self.assertEqual(ctx.exception.status_code, 403)

        # Reception submits deletion request
        del_req = submit_deletion_request(
            DeletionRequestCreate(
                patient_id=pid,
                target_table="patient_history_entries",
                target_record_id=entry["id"],
                reason="Duplicate wrong entry created by mistake",
            ),
            self.db,
            rec,
        )
        self.assertEqual(del_req["status"], "Pending")

        # Approve without confirm=True must fail
        with self.assertRaises(HTTPException) as conf_ctx:
            review_deletion_request(del_req["id"], DeletionReviewRequest(decision="approve", confirm=False), self.db, admin)
        self.assertEqual(conf_ctx.exception.status_code, 400)

        # Admin approves with confirm=True -> permanently deleted & timeline updated
        rev = review_deletion_request(del_req["id"], DeletionReviewRequest(decision="approve", confirm=True), self.db, admin)
        self.assertEqual(rev["status"], "Approved")
        timeline = get_patient_history(pid, self.db, rec)
        self.assertFalse(any(e["id"] == entry["id"] for e in timeline["history_entries"]))

        # Data correction workflow
        corr = submit_data_correction_request(
            DataCorrectionCreate(
                target_table="patients",
                target_record_id=pid,
                wrong_data="Wrong Name",
                correct_data="Hamza Ali",
                reason="Reception typo",
            ),
            self.db,
            rec,
        )
        self.assertEqual(corr["status"], "Pending")
        resolved = resolve_data_correction(
            corr["id"],
            DataCorrectionResolve(status="Corrected", apply_fields={"full_name": "Hamza Ali"}),
            self.db,
            admin,
        )
        self.assertEqual(resolved["status"], "Corrected")
        self.assertGreater(self.db.query(AuditLog).count(), 0)

    def test_02_appointments_statuses_and_statistics_dashboard(self):
        admin = self._user("admin")
        rec = self._user("reception1")
        doc = self._user("dr_icu1")

        reg = register_patient(
            RegisterPatientRequest(full_name="Critical Case", age=61, chief_complaint="Chest pain"),
            self.db,
            rec,
        )
        vid = reg["visit_id"]
        pid = reg["patient_id"]

        # Book appointment today
        from datetime import datetime
        appt = create_appointment(
            AppointmentCreateRequest(
                patient_id=pid,
                doctor_id=doc.id,
                scheduled_at=datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
                reason="Cardiology review",
            ),
            self.db,
            rec,
        )
        update_appointment_status(appt["id"], AppointmentStatusUpdate(status="checked_in"), self.db, rec)

        # Reception blocked from sensitive status change
        with self.assertRaises(HTTPException) as role_ctx:
            require_roles("doctor", "admin")(rec)
        self.assertEqual(role_ctx.exception.status_code, 403)

        # Marking Critical without confirm/reason fails
        with self.assertRaises(HTTPException) as bad_ctx:
            _run(update_visit_patient_status(vid, VisitStatusUpdateRequest(patient_status="Critical", confirm=False), self.db, doc))
        self.assertEqual(bad_ctx.exception.status_code, 400)

        # Mark Critical then Deceased with confirmation & reason
        st1 = _run(update_visit_patient_status(vid, VisitStatusUpdateRequest(patient_status="Critical", confirm=True, reason="Acute MI"), self.db, doc))
        self.assertEqual(st1["patient_status"], "Critical")

        stats1 = get_hospital_statistics(db=self.db, current_user=admin)
        self.assertGreaterEqual(stats1["kpis"]["critical_patients"], 1)
        self.assertGreaterEqual(stats1["kpis"]["appointments_today"], 1)

        st2 = _run(update_visit_patient_status(vid, VisitStatusUpdateRequest(patient_status="Deceased", confirm=True, reason="Cardiac arrest"), self.db, doc))
        self.assertEqual(st2["patient_status"], "Deceased")

        stats2 = get_hospital_statistics(db=self.db, current_user=admin)
        self.assertGreaterEqual(stats2["kpis"]["deceased_patients"], 1)

    def test_03_cross_hospital_qr_consent_and_doctor_public_qr(self):
        admin = self._user("admin")
        rec = self._user("reception1")
        doc1 = self._user("dr_icu1")
        lab1 = self._user("lab1")

        # Register Hospital #2 and a doctor there
        hosp2 = create_hospital(
            HospitalCreateRequest(code="HOSP-02", name="Lahore City Hospital", hospital_type="General"),
            self.db,
            admin,
        )
        admin_create_user(
            AdminCreateUserRequest(
                username="dr_hosp2",
                full_name="Dr. Nadia Khan (Hosp 2)",
                role="doctor",
                hospital_id=hosp2["id"],
                password="Hosp2User@2026",
            ),
            self.db,
            admin,
        )
        doc2 = self._user("dr_hosp2")

        # Register patient at Hospital #1 (auto-generates QR)
        reg = register_patient(
            RegisterPatientRequest(full_name="Zainab Bibi", age=48, blood_group="B+", chief_complaint="Asthma"),
            self.db,
            rec,
        )
        pid = reg["patient_id"]
        qr_uid = reg["patient_qr_uid"]
        self.assertTrue(qr_uid.startswith("TIQ-PQR-"))

        add_patient_allergy(pid, AllergyCreateRequest(allergen="Penicillin", severity="Severe", reaction="Anaphylaxis"), self.db, doc1)
        create_prescription(
            pid,
            PrescriptionCreateRequest(
                notes="Avoid beta-lactams",
                medications=[MedicationItem(drug_name="Warfarin", dosage="5mg", frequency="OD", duration_days=30, is_high_risk=True)],
            ),
            self.db,
            doc1,
        )
        add_lab_report(pid, LabReportCreateRequest(test_name="INR", result_summary="2.4", is_critical=False), self.db, lab1)

        # Doctor at Hospital #2 scans QR -> Full 7-tab summary + CrossHospitalAccessLog recorded
        scan_full = scan_qr_code(QRScanRequest(qr_uid=qr_uid, purpose="Consultation"), self.db, doc2)
        self.assertTrue(scan_full["is_cross_hospital"])
        self.assertEqual(scan_full["consent_level"], "full")
        self.assertEqual(scan_full["medications"][0]["drug_name"], "Warfarin")
        self.assertEqual(scan_full["allergies_and_alerts"]["allergies"][0]["allergen"], "Penicillin")
        self.assertEqual(scan_full["lab_reports"][0]["test_name"], "INR")

        # Patient disables cross-hospital sharing consent -> Limited summary only
        update_patient_consent(
            pid,
            ConsentUpdateRequest(
                allow_cross_hospital_access=False,
                share_full_history=False,
                share_medications=False,
                share_lab_reports=False,
                emergency_override_allowed=True,
            ),
            self.db,
            rec,
        )
        scan_limited = scan_qr_code(QRScanRequest(qr_uid=qr_uid, purpose="Consultation"), self.db, doc2)
        self.assertEqual(scan_limited["consent_level"], "limited")
        self.assertEqual(scan_limited["medications"], [])
        self.assertEqual(scan_limited["lab_reports"], [])
        self.assertEqual(len(scan_limited["allergies_and_alerts"]["allergies"]), 1)

        # Revoked QR blocks future scans
        revoke_qr_code(qr_uid, self.db, rec)
        with self.assertRaises(HTTPException) as rev_ctx:
            scan_qr_code(QRScanRequest(qr_uid=qr_uid, purpose="Consultation"), self.db, doc2)
        self.assertEqual(rev_ctx.exception.status_code, 403)

        # Doctor Public QR exposes professional profile without password/private data
        dqr = generate_doctor_qr(doc1.id, QRGenerateRequest(), self.db, admin)
        pub = get_doctor_public_qr_profile(dqr["qr_uid"], self.db)
        self.assertEqual(pub["full_name"], doc1.full_name)
        self.assertNotIn("password_hash", pub)

        # Cross-hospital access logs recorded
        logs = list_qr_access_logs(patient_id=pid, db=self.db, current_user=admin)
        self.assertGreaterEqual(len(logs), 2)
        self.assertGreater(self.db.query(CrossHospitalAccessLog).count(), 1)

    def test_04_v3_ui_routes_registered(self):
        paths = {getattr(r, "path", None) for r in app.routes}
        for page in ("/admin", "/statistics", "/appointments", "/patients", "/doctors", "/qr-scan", "/admin/users", "/admin/governance", "/settings"):
            self.assertIn(page, paths)

    def test_05_hospital_decided_beds_and_resources(self):
        admin = self._user("admin")
        h = create_hospital(
            HospitalCreateRequest(
                code="HOSP-03",
                name="Sialkot Surgical Hub",
                hospital_type="Specialty",
                opd_beds_count=6,
                ot_beds_count=2,
                icu_beds_count=5,
                ventilators_count=8,
                ambulances_count=4,
                scan_rooms_count=3,
                pharmacy_units_count=2,
                blood_bank_units_count=2,
            ),
            self.db,
            admin,
        )
        hid = h["id"]
        self.assertEqual(h["bed_summary"]["total"], 13)
        self.assertEqual(h["bed_summary"]["by_department"]["OPD"]["total"], 6)
        self.assertEqual(h["bed_summary"]["by_department"]["OT"]["total"], 2)
        self.assertEqual(h["bed_summary"]["by_department"]["ICU"]["total"], 5)
        self.assertEqual(h["ventilators_count"], 8)
        self.assertEqual(h["ambulances_count"], 4)

        beds = list_beds(hospital_id=hid, db=self.db, current_user=admin)
        self.assertEqual(len(beds), 13)

        # Occupy 2 OPD beds in HOSP-03
        opd_beds = self.db.query(Bed).filter(Bed.hospital_id == hid, Bed.department == "OPD").all()
        opd_beds[0].is_occupied = True
        opd_beds[1].is_occupied = True
        self.db.commit()

        # Reducing OPD below occupied count (2 -> 1) must raise 400
        with self.assertRaises(HTTPException) as bad_ctx:
            update_hospital_resources(
                hid,
                HospitalResourcesUpdateRequest(
                    opd_beds_count=1,
                    ot_beds_count=2,
                    icu_beds_count=7,
                    ventilators_count=10,
                    ambulances_count=5,
                    scan_rooms_count=3,
                    pharmacy_units_count=2,
                    blood_bank_units_count=3,
                ),
                self.db,
                admin,
            )
        self.assertEqual(bad_ctx.exception.status_code, 400)

        # Reducing OPD to 3 (>= 2 occupied) & increasing ICU to 7 succeeds
        updated = update_hospital_resources(
            hid,
            HospitalResourcesUpdateRequest(
                opd_beds_count=3,
                ot_beds_count=2,
                icu_beds_count=7,
                ventilators_count=10,
                ambulances_count=5,
                scan_rooms_count=3,
                pharmacy_units_count=2,
                blood_bank_units_count=3,
            ),
            self.db,
            admin,
        )
        self.assertEqual(updated["bed_summary"]["by_department"]["OPD"]["total"], 3)
        self.assertEqual(updated["bed_summary"]["by_department"]["ICU"]["total"], 7)
        self.assertEqual(updated["bed_summary"]["total"], 12)

        stats = get_hospital_statistics(hospital_id=hid, db=self.db, current_user=admin)
        self.assertEqual(stats["kpis"]["beds_total"], 12)
        self.assertEqual(stats["kpis"]["beds_occupied"], 2)
        self.assertEqual(stats["kpis"]["ventilators_total"], 10)
        self.assertEqual(stats["kpis"]["ambulances_total"], 5)

    def test_06_admin_direct_write_and_delete_records_and_history(self):
        admin = self._user("admin")
        rec = self._user("reception1")
        doc = self._user("dr_opd1")

        # Reception blocked from Admin direct endpoints
        with self.assertRaises(HTTPException) as ctx:
            require_roles("admin")(rec)
        self.assertEqual(ctx.exception.status_code, 403)

        # Create patient + visit + bed occupancy + history + note
        reg = register_patient(
            RegisterPatientRequest(full_name="Typo Entry Patient", age=33, chief_complaint="Typo pain"),
            self.db,
            rec,
        )
        pid = reg["patient_id"]
        vid = reg["visit_id"]

        bed = self.db.query(Bed).filter(Bed.is_occupied == False).first()  # noqa: E712
        bed.is_occupied = True
        visit = self.db.query(Visit).filter(Visit.id == vid).first()
        visit.assigned_bed_id = bed.id
        visit.stage = "admitted"
        self.db.commit()

        hist = add_patient_history_entry(
            pid,
            HistoryEntryCreate(visit_id=vid, entry_type="History", summary="Wrong initial history"),
            self.db,
            doc,
        )
        note = TreatmentNote(visit_id=vid, doctor_id=doc.id, note_type="Progress", content="Wrong note text")
        self.db.add(note)
        self.db.commit()
        self.db.refresh(note)

        # Browse/search via admin_browse_records
        browsed = admin_browse_records(q="Typo Entry", db=self.db, current_user=admin)
        self.assertTrue(any(p["id"] == pid for p in browsed["patients"]))
        self.assertTrue(any(v["id"] == vid for v in browsed["visits"]))
        self.assertGreaterEqual(len(browsed["history"]), 2)

        # Admin direct write/edit on wrong history entry & visit
        admin_direct_edit_history(
            "patient_history_entries",
            hist["id"],
            AdminEditHistoryRequest(reason="Fixed wrong clinical summary", summary_or_content="Corrected patient history"),
            self.db,
            admin,
        )
        admin_edit_visit_record(
            vid,
            AdminEditVisitRequest(reason="Correcting chief complaint", chief_complaint="Corrected abdominal pain"),
            self.db,
            admin,
        )

        # Admin direct permanent delete of wrong TreatmentNote
        with self.assertRaises(HTTPException) as c_ctx:
            admin_direct_delete_history("treatment_notes", note.id, reason="Mistake", confirm=False, db=self.db, current_user=admin)
        self.assertEqual(c_ctx.exception.status_code, 400)

        admin_direct_delete_history("treatment_notes", note.id, reason="Duplicate wrong note", confirm=True, db=self.db, current_user=admin)
        self.assertIsNone(self.db.query(TreatmentNote).filter(TreatmentNote.id == note.id).first())

        # Admin direct permanent delete of Visit -> frees occupied bed
        admin_direct_delete_visit(vid, reason="Entered wrong duplicate visit", confirm=True, db=self.db, current_user=admin)
        self.assertIsNone(self.db.query(Visit).filter(Visit.id == vid).first())
        self.db.refresh(bed)
        self.assertFalse(bed.is_occupied)

        # Admin direct permanent delete of Patient (cascades remaining history/QR)
        admin_direct_delete_patient(pid, reason="Wrong test patient registration", confirm=True, db=self.db, current_user=admin)
        self.assertIsNone(self.db.query(Patient).filter(Patient.id == pid).first())

        # Audit logs recorded for direct write & delete actions
        actions = {a.action for a in self.db.query(AuditLog).all()}
        self.assertIn("ADMIN_EDIT_HISTORY", actions)
        self.assertIn("ADMIN_EDIT_VISIT", actions)
        self.assertIn("PERMANENT_DELETE_HISTORY", actions)
        self.assertIn("PERMANENT_DELETE_VISIT", actions)
        self.assertIn("PERMANENT_DELETE_PATIENT", actions)

    def test_07_discharge_pdf_qr_and_patient_history_form(self):
        rec = self._user("reception1")
        doc = self._user("dr_opd1")

        reg = register_patient(
            RegisterPatientRequest(full_name="Discharge QR Patient", age=44, blood_group="O+", chief_complaint="Recovering pneumonia"),
            self.db,
            rec,
        )
        pid = reg["patient_id"]
        vid = reg["visit_id"]
        visit = self.db.query(Visit).filter(Visit.id == vid).first()
        visit.stage = "admitted"
        visit.assigned_doctor_id = doc.id
        self.db.commit()

        # Submit Discharge Patient History Form
        hf = submit_discharge_history_form(
            pid,
            DischargeHistoryFormRequest(
                visit_id=vid,
                entry_type="History",
                summary="History of mild asthma, responded well to antibiotics",
                details="Follow up in OPD after 7 days",
                chronic_diseases="Mild Asthma",
                allergies_summary="Sulfa drugs",
            ),
            self.db,
            rec,
        )
        self.assertTrue(hf["patient_qr_uid"].startswith("TIQ-PQR-"))
        self.assertEqual(hf["chronic_diseases"], "Mild Asthma")
        self.assertEqual(hf["allergies_summary"], "Sulfa drugs")

        # Complete discharge
        dis = _run(discharge_patient(vid, DischargeRequest(discharge_summary="Stable and cleared for home recovery."), self.db, doc))
        self.assertEqual(dis["stage"], "discharged")
        self.assertTrue(dis["patient_qr_uid"].startswith("TIQ-PQR-"))
        self.assertEqual(dis["qr_image_url"], f"/api/qr/code/{dis['patient_qr_uid']}/image")
        self.assertEqual(len(dis["history_entries"]), 1)

        # Listing on Discharge Desk returns QR + history entries
        desk_list = list_discharge_and_archived(self.db, rec)
        matched = [x for x in desk_list if x["visit_id"] == vid]
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]["patient_qr_uid"], dis["patient_qr_uid"])

        # Generate PDF with embedded scannable QR image + Patient History section
        pdf_resp = generate_discharge_pdf(vid, self.db, rec)
        self.assertEqual(pdf_resp.media_type, "application/pdf")
        raw_pdf, pid_str = _render_discharge_pdf_bytes(visit, self.db, rec.id)
        self.assertTrue(raw_pdf.startswith(b"%PDF-"))
        self.assertIn(b"/Image", raw_pdf)
        self.assertGreater(len(raw_pdf), 2500)

    def test_08_public_showcase_3d_images_and_no_phi(self):
        showcase = get_public_showcase(self.db)
        self.assertGreaterEqual(showcase["metrics"]["active_hospitals"], 1)
        self.assertGreaterEqual(len(showcase["doctors"]), 6)
        hosp1 = showcase["hospitals"][0]
        self.assertEqual(hosp1["image_url"], "/static/images/hospital_hero.jpg")
        for doc in showcase["doctors"]:
            self.assertTrue(doc["profile_photo_url"].startswith("/static/images/"))
            self.assertNotIn("password_hash", doc)
            self.assertNotIn("email", doc)
            self.assertNotIn("phone", doc)


if __name__ == "__main__":
    unittest.main()
