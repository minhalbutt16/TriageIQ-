import os
import unittest
from fastapi import HTTPException
from starlette.requests import Request

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
TEST_DB = os.path.join(TEST_DIR, ".test_module1.db")
if os.path.exists(TEST_DB):
    os.remove(TEST_DB)

os.environ["APP_ENV"] = "development"
os.environ["TRIAGEIQ_SECRET_KEY"] = "test-secret-key-module1"
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB}"

from app.auth import require_roles  # noqa: E402
from app.database import Base, SessionLocal, engine, ensure_schema_columns  # noqa: E402
from app.models import User  # noqa: E402
from app.routers.admin_hospital_routes import (  # noqa: E402
    AddDoctorSkillRequest,
    AdminCreateUserRequest,
    AdminUserStatusUpdate,
    DoctorRegisterRequest,
    HospitalCreateRequest,
    HospitalUpdateRequest,
    add_doctor_skill,
    admin_create_user,
    admin_update_user_status,
    create_hospital,
    list_registered_doctors,
    register_doctor,
    remove_doctor_skill,
    update_hospital,
)
from app.routers.auth_routes import (  # noqa: E402
    ChangePasswordRequest,
    LoginRequest,
    PasswordResetApproveBody,
    PasswordResetRequestBody,
    approve_password_reset,
    change_password,
    login,
    request_password_reset,
)
from app.seed import seed_initial_data  # noqa: E402


def _req() -> Request:
    return Request({"type": "http", "method": "POST", "path": "/api/auth/login", "headers": [], "client": ("127.0.0.1", 50000)})


class Module1EnterpriseTests(unittest.TestCase):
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

    def test_01_hospital_crud(self):
        admin = self._user("admin")
        hosp = create_hospital(
            HospitalCreateRequest(
                code="HOSP-02",
                name="Narowal Trauma Center",
                address="GT Road, Narowal",
                phone="0542-555123",
                email="trauma@narowal.pk",
                hospital_type="Trauma",
            ),
            self.db,
            admin,
        )
        self.assertEqual(hosp["code"], "HOSP-02")
        self.assertEqual(hosp["status"], "active")

        upd = update_hospital(hosp["id"], HospitalUpdateRequest(status="inactive"), self.db, admin)
        self.assertEqual(upd["status"], "inactive")

    def test_02_admin_only_user_creation_and_password_policy(self):
        admin = self._user("admin")
        reception = self._user("reception1")

        # Reception cannot create admin or user accounts
        with self.assertRaises(HTTPException) as ctx:
            require_roles("admin")(reception)
        self.assertEqual(ctx.exception.status_code, 403)

        # Weak password rejected
        with self.assertRaises(HTTPException) as weak_ctx:
            admin_create_user(
                AdminCreateUserRequest(
                    username="staff_weak",
                    full_name="Weak Pass",
                    role="hospital_staff",
                    password="weak",
                ),
                self.db,
                admin,
            )
        self.assertEqual(weak_ctx.exception.status_code, 422)

        # Admin creates account with auto-generated strong temp password
        created = admin_create_user(
            AdminCreateUserRequest(
                username="staff_ahmed",
                full_name="Ahmed Raza",
                email="ahmed@triageiq.pk",
                role="hospital_staff",
                hospital_id=1,
            ),
            self.db,
            admin,
        )
        self.assertTrue(created["must_change_password"])
        temp_pw = created["temporary_password"]

        # Login succeeds with must_change_password=True
        res = login(LoginRequest(username="staff_ahmed", password=temp_pw), _req(), self.db)
        self.assertTrue(res["must_change_password"])

        # User changes password on first login
        u_obj = self._user("staff_ahmed")
        change_password(
            ChangePasswordRequest(current_password=temp_pw, new_password="StrongPass@2026"),
            self.db,
            u_obj,
        )
        res2 = login(LoginRequest(username="staff_ahmed", password="StrongPass@2026"), _req(), self.db)
        self.assertFalse(res2["must_change_password"])

    def test_03_account_lockout_and_admin_password_reset(self):
        admin = self._user("admin")
        admin_create_user(
            AdminCreateUserRequest(
                username="rec_locktest",
                full_name="Lock Test",
                email="locktest@triageiq.pk",
                role="reception",
                password="InitPass@2026",
            ),
            self.db,
            admin,
        )

        # 5 wrong attempts trigger lockout
        for _ in range(5):
            with self.assertRaises(HTTPException) as bad_ctx:
                login(LoginRequest(username="rec_locktest", password="WrongPassword!1"), _req(), self.db)
            self.assertEqual(bad_ctx.exception.status_code, 401)

        with self.assertRaises(HTTPException) as lock_ctx:
            login(LoginRequest(username="rec_locktest", password="InitPass@2026"), _req(), self.db)
        self.assertEqual(lock_ctx.exception.status_code, 423)

        # Request reset & admin approves -> unlocks & issues new temp password
        rr = request_password_reset(PasswordResetRequestBody(username_or_email="rec_locktest"), self.db)
        approved = approve_password_reset(PasswordResetApproveBody(reset_id=rr["request_id"]), self.db, admin)
        res = login(LoginRequest(username="rec_locktest", password=approved["temporary_password"]), _req(), self.db)
        self.assertTrue(res["must_change_password"])

        # Admin deactivate blocks login
        u = self._user("rec_locktest")
        admin_update_user_status(u.id, AdminUserStatusUpdate(is_active=False, unlock=False), self.db, admin)
        with self.assertRaises(HTTPException) as deact_ctx:
            login(LoginRequest(username="rec_locktest", password=approved["temporary_password"]), _req(), self.db)
        self.assertEqual(deact_ctx.exception.status_code, 403)

    def test_04_doctor_registration_and_skills(self):
        admin = self._user("admin")
        doc = register_doctor(
            DoctorRegisterRequest(
                username="dr_cardio1",
                full_name="Dr. Tariq Mahmood",
                email="tariq@triageiq.pk",
                phone="0300-9876543",
                hospital_id=1,
                department="ICU",
                specialization="Cardiology",
                qualification="MBBS, FCPS (Cardiology)",
                experience_years=11,
                consultation_fee=2500.0,
                availability_schedule="Mon-Fri 09:00-15:00",
                certifications="ACLS, Interventional Fellowship",
                skills=["Cardiology", "Emergency Care", "Echocardiography"],
            ),
            self.db,
            admin,
        )
        self.assertEqual(doc["experience_years"], 11)
        skill_names = {s["name"] for s in doc["skills"]}
        self.assertIn("Cardiology", skill_names)
        self.assertIn("Echocardiography", skill_names)  # custom skill

        # Add another skill and remove one
        added = add_doctor_skill(doc["user_id"], AddDoctorSkillRequest(skill_name="Pediatrics"), self.db, admin)
        self.assertIn("Pediatrics", {s["name"] for s in added["skills"]})

        ped_id = next(s["skill_id"] for s in added["skills"] if s["name"] == "Pediatrics")
        removed = remove_doctor_skill(doc["user_id"], ped_id, self.db, admin)
        self.assertNotIn("Pediatrics", {s["name"] for s in removed["skills"]})

        filtered = list_registered_doctors(hospital_id=1, skill="Echocardiography", db=self.db, current_user=admin)
        self.assertTrue(any(d["username"] == "dr_cardio1" for d in filtered))


if __name__ == "__main__":
    unittest.main()
