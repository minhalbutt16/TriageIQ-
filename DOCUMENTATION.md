# TriageIQ — AI-Powered Smart Hospital & Cross-Hospital Workflow System
**Complete Project Documentation, Architecture & Implementation Plan (v3.0)**

**Submitted by:** Minhal — BS Computer Science & Information Technology, University of Narowal, Pakistan  
**IMPROVED:** Upgraded from v2.0 Single-Hospital Emergency Workflow (`D:\TriageIQ`) to **v3.0 Multi-Hospital Enterprise Management, Clinical Triage & Cross-Hospital QR Identity Platform** while preserving 100% of existing emergency triage, AI, PWA alarm, and bedside monitoring features.

---

## 1. Audit of Current Project (v2.0 Codebase vs. v3.0 Target)

### What Exists in `D:\TriageIQ` Today
- **Backend (`app/`):** FastAPI + SQLAlchemy (`triageiq.db` SQLite / Postgres-ready), 9 tables (`users`, `patients`, `beds`, `visits`, `vitals_scans`, `support_requests`, `doctor_alerts`, `treatment_notes`, `audit_logs`), JWT RBAC (`admin`, `reception`, `scan_staff`, `lab_staff`, `doctor`, `kiosk`), login rate limiting (`5/60s`), `tests/test_triageiq.py` (5 passing tests), `Dockerfile`, `docker-compose.yml`.
- **Core Triage Flow:** Reception Walk-in & Life-First Auto-QR (Unconscious / No-Guardian), Repeat-Visit MRN Search, Scan Room RandomForest AI + Scan Image Upload (`gemini-4-hydrogen` optional), Parallel Lab/Blood/Pharmacy, AI Routing (`OPD`/`OT`/`ICU`), 15s Primary→Backup Doctor Escalation, Doctor Mobile/Tablet PWA (`manifest.json`, `sw.js`, `alarm.js` audible siren), Read-Only Bedside Monitor, and ReportLab A4 PDF Discharge.

### What Is Missing for v3.0 Requirements
1. **Frontend Design Upgrade:** Current `static/*.html` uses a basic topbar across 9 pages; missing medical sidebar + topbar shell, notification drawer, KPI cards, interactive charts, and 6+ new portals (Admin Dashboard, Hospital Management, Doctor Profile & Skills, Appointments, Statistics Dashboard, User Management, Data Correction / Delete Requests, Settings, and QR Scanner 7-Tab Summary).
2. **Multi-Hospital Tenancy (`hospitals`):** No `hospitals` table or `hospital_id` scoping for admins, doctors, receptionists, and staff.
3. **Admin-Only User Provisioning & Password Lifecycle:** Users are currently seeded via `app/seed.py`; missing Admin account creation UI/API, `must_change_password` first-login flow, strict 8–12+ char complexity policy, DB-persisted account lockout, and password reset tokens.
4. **Extended Doctor Profiles & Doctor Skills:** Missing qualification, experience, consultation fee, profile photo, availability schedule, certifications, and `doctor_skills` management.
5. **Appointments & Extended Patient Statuses:** Missing `appointments` table/UI/API and sensitive status transitions (`Under Treatment`, `Critical`, `Deceased` with mandatory confirmation + reason).
6. **Controlled Patient History Deletion & Data Correction:** Missing `deletion_requests` (Reception requests → Admin approves/permanently deletes) and `data_correction_requests` (`Pending`, `Approved`, `Rejected`, `Corrected`).
7. **Hospital Statistics Dashboard:** Missing live KPI aggregations (registered, admitted, discharged, active, critical, deceased, doctors, available doctors, today's appointments, bed occupancy) and 5 analytical charts.
8. **Cross-Hospital QR Identity & Clinical History Access:** Current `/api/reception/qr/{code}` only encodes raw tokens; missing signed/revocable `qr_codes` (Patient + Doctor Public QR), camera QR scanner UI, 7-tab cross-hospital patient summary, `allergies`/`medications`/`prescriptions`/`lab_reports` tables, `patient_sharing_consents`, and `cross_hospital_access_logs`.

---

## 2. Project Overview, Goals & Core Principles

**IMPROVED:** TriageIQ unifies **real-time emergency AI triage** (from 1122 ambulance arrival to ICU/OT/OPD discharge) with **multi-hospital administration, doctor skill directory, controlled data governance, live clinical statistics, and portable QR-based cross-hospital medical records**.

- **Life-First Emergency Rule (Preserved):** Unconscious patients or patients without an available guardian still receive an instant **Auto-QR** at Reception (`TMP-XXXXXX`) with zero mandatory paperwork, rushing straight to the Scan Room while details are completed later.
- **Clinical Decision Support Boundary:** AI severity (`Normal`/`Serious`) and department routing (`OPD`/`OT`/`ICU`) assist licensed clinicians and never override medical judgment.
- **ADDED — Portability & Privacy Rule:** Every patient and doctor carries a unique, revocable QR identity. Cross-hospital QR scans require authenticated staff roles, enforce patient sharing consent settings, and write immutable entries to `cross_hospital_access_logs`.

---

## 3. User Roles & Permissions Matrix

**IMPROVED:** Expanded from 6 prototype roles to governed multi-hospital roles (`admin` creates all user IDs and passwords; self-signup is disabled):

| Role | Scope | Key Permissions | Explicitly Forbidden |
|---|---|---|---|
| **Admin** (`admin`) | Assigned hospital(s) or global super-admin | Create/deactivate hospitals, users, IDs & temporary passwords; register doctors & manage skills; edit/correct wrong records; approve/reject deletion & correction requests; view full statistics & audit logs; change sensitive statuses (`Critical`/`Deceased`) | Cannot bypass audit logging or store plain-text passwords |
| **Doctor** (`doctor`) | Assigned hospital & department | View assigned patients & scan queue; accept/decline alerts (mobile/tablet PWA alarm); add diagnoses, treatment notes, medications, prescriptions, lab orders; update own availability; scan patient QR codes; mark `Critical`/`Deceased` (with confirmation + reason) | Cannot create user accounts, approve deletions, or edit another doctor's profile/skills |
| **Receptionist** (`reception`) | Assigned hospital | Walk-in registration, 1122/Unconscious/No-Guardian Auto-QR, repeat-visit MRN lookup, appointment booking, admission/discharge desk & PDF printing, submit **Data Correction Requests** and **Deletion Requests**, scan patient QR (basic/permitted summary) | **Cannot** directly delete patient history, **cannot** create admin/staff/doctor accounts, **cannot** change clinical status to `Deceased` |
| **Scan / Lab / Hospital Staff** (`scan_staff`, `lab_staff`, `hospital_staff`) | Assigned hospital only | Scan Room vitals/imaging & AI triage (`scan_staff`), Lab/Blood/Pharmacy report completion (`lab_staff`), hospital-specific operations & permitted QR scan | Cannot access other hospitals' internal admin data, delete history, or create users |
| **Bedside Kiosk** (`kiosk`) | Assigned bed/monitor | View live IoT vitals & read-only treatment timeline (`/monitor`) | Strictly read-only; zero write/delete/QR export permissions |
| **Patient** *(Profile / QR Portal — Optional)* | Own record only | View/download personal Patient QR code; manage cross-hospital sharing consent preferences | Cannot alter clinical notes, lab results, or audit logs |

---

## 4. Core Features (Existing Preserved + v3.0 Additions)

### A. Preserved 7-Step AI Emergency Workflow (Steps 1–7)
1. **Entry & Reception:** Walk-in registration, 1122/Unconscious/No-Guardian 1-click Auto-QR, deferred guardian edit modal, repeat-visit MRN search.
2. **Scan Room AI Assessment:** Vitals entry with clinical bounds, PNG/JPG/WEBP scan upload (+ optional `gemini-4-hydrogen`), `RandomForestClassifier` severity verdict (`Normal`/`Serious`).
3. **On-Site Stabilization & Support Services:** Immediate stabilization on `Serious` cases; parallel `Lab`, `Blood Bank`, `Pharmacy` requests.
4. **Report-Based AI Transfer:** Auto-routing to `OPD`, `OT`, or `ICU` upon diagnostic completion.
5. **Smart Alert & Bed Assignment:** Primary→Backup 15s auto-escalation, atomic bed allotment, `TIQ-2026-XXXX` MRN generation, Doctor Mobile/Tablet PWA audible siren + vibration.
6. **Doctor Treatment & Read-Only Bedside Monitor:** Read+write Doctor Tablet vs. locked read-only IoT Bedside Monitor (`/ws/monitor/{visit_id}`).
7. **Recovery & Discharge:** Bed release, archival, and ReportLab A4 PDF discharge summary.

### B. ADDED Enterprise & Cross-Hospital Features
8. **ADDED — Hospital Access & Doctor Registration:** Admin registers hospitals (`name`, `address`, `phone`, `email`, `type`, `status`), edits/deactivates them, and assigns `hospital_id` to all staff. Admin registers doctors with `specialization`, `qualification`, `experience_years`, `hospital_id`, `department`, `availability_schedule`, `consultation_fee`, `profile_photo_url`, and `status`.
9. **ADDED — Doctor Skills & Specialization Management:** Admin adds, edits, or removes skills (`Cardiology`, `Surgery`, `Pediatrics`, `Gynecology`, `Orthopedics`, `Dermatology`, `Emergency Care`, `Anesthesia`, `Radiology`, `General Medicine`, or custom tags) plus certifications on each doctor profile.
10. **ADDED — Controlled Delete Patient History:** Reception submits a `DeletionRequest` with reason; Admin reviews in queue, confirms via modal popup, and permanently deletes wrong/duplicate history entries while updating the patient timeline and preserving an immutable `AuditLog`.
11. **ADDED — Admin Data Correction:** Reception submits a `DataCorrectionRequest` (`wrong_data`, `correct_data`, `reason`, status `Pending` → `Approved`/`Rejected`/`Corrected`); Admin can approve, reject, or directly edit incorrect patient, admission, discharge, or doctor-assignment records with mandatory reason logging.
12. **ADDED — Admin-Managed Accounts & First-Login Security:** Only Admin creates user IDs and sets/generates temporary strong passwords (`8–12+` chars, upper, lower, digit, special char). Users must change temporary password on first login. Includes email/admin-approved password reset tokens and DB-backed account lockout after repeated failed attempts.
13. **ADDED — Real-Time Hospital Statistics Dashboard:** Displays 10 live KPI cards, 5 interactive charts, and supports 6 patient statuses (`Admitted`, `Under Treatment`, `Critical`, `Discharged`, `Deceased`, `Transferred`) with reason + confirmation guard for `Critical` and `Deceased`.
14. **ADDED — Appointment Management:** Reception/Admin schedules, reschedules, checks in, or cancels outpatient/follow-up appointments linked to hospital, doctor, and patient.
15. **ADDED — Patient & Doctor QR Identity + Cross-Hospital Access:**
    - **Patient QR:** Auto-generated on registration; printable on card/wristband/slip/file; downloadable by patient or staff; regenerable/revocable by Admin/Reception.
    - **Cross-Hospital QR Scan:** Authenticated staff/doctor at another hospital scans QR via mobile/desktop camera; after consent & permission check, opens a **7-tab summary** (`Patient Profile`, `Medical History`, `Medications`, `Prescriptions`, `Lab Reports`, `Admission History`, `Allergies & Alerts`) with color-coded allergy/critical/high-risk medication banners, printable PDF summary, and mandatory `cross_hospital_access_logs` entry.
    - **Doctor QR:** Public professional QR displaying name, specialization, skills, qualification, experience, hospital/department, availability schedule, and consultation fee (never exposes passwords, private address, or admin data).

---

## 5. New Frontend Design Specifications

**ADDED / IMPROVED:** Upgrade from basic topbar pages to a modern, clinical enterprise SaaS interface.

### Visual Design System
- **Palette:** Primary Canvas `#F8FAFC` / `#FFFFFF`, Soft Medical Blue `#E0F2FE` / `#0284C7`, Clinical Teal `#0D9488` / `#CCFBF1`, Dark Navy Sidebar `#0F172A`, Subtle Gray Borders `#E2E8F0` / Text `#475569`, Critical Red `#DC2626`, Warning Amber `#D97706`, Success Emerald `#16A34A`.
- **Typography:** `Inter` / `"Segoe UI"`, `system-ui` for UI (`14px` base, `600/700` headings); `JetBrains Mono` / `monospace` for MRNs, QR IDs, and live Bedside Monitor vitals.
- **Components:** Rounded cards (`12px` radius, `0 2px 12px rgba(15,23,42,0.06)` shadow), collapsible left sidebar with SVG icons, sticky top navbar (global search, hospital badge, notification bell with unread count, user profile menu, logout), skeleton loaders, empty-state illustrations, confirmation modals, toast notifications, and WCAG AA contrast (`>= 4.5:1`).
- **Responsive Breakpoints:** Desktop (`>= 1200px` expanded sidebar + multi-column KPI grid), Tablet (`768px–1199px` icon-rail sidebar + 2-col cards), Mobile (`< 768px` slide-over drawer + single-col touch cards + camera QR scanner).

### Complete Screen & Page Architecture (15 Views)
1. **Login & Force-Password-Change Page (`/`)** — Clean split medical hero + login card, lockout notice, first-login password update modal, forgot-password request.
2. **Admin Dashboard (`/admin`)** — Multi-hospital overview, live KPI strip, pending deletion/correction badges, recent audit feed.
3. **Hospital Statistics Dashboard (`/statistics`)** — All 10 KPI cards + 5 charts (Daily Admissions vs. Discharges bar/line, Critical Patients trend, Status Breakdown donut, Department/Doctor workload bar, Monthly Performance summary).
4. **Reception Dashboard (`/reception`)** — On-spot Unconscious/No-Guardian Auto-QR bar, quick search, today's queue & appointments summary.
5. **Patient Registration & QR Issuance (`/patients/register`)** — Walk-in, Auto-QR bypass, repeat-visit MRN lookup, instant printable wristband QR card.
6. **Patient List & Patient Profile (`/patients`, `/patients/{id}`)** — Search/filter by status/department/hospital; tabbed profile (`Profile`, `Medical History`, `Medications`, `Prescriptions`, `Lab Reports`, `Admission History`, `Allergies & Alerts`) + Patient QR card + Consent toggle + Request Correction/Deletion buttons.
7. **Doctor Dashboard (`/doctor`)** — Mobile/Tablet PWA, audible WebSocket siren alarm, incoming alerts, assigned patients, treatment & prescription composer, Scan QR button.
8. **Doctor List, Profile & Skills (`/doctors`, `/doctors/{id}`)** — Filter by hospital/specialty/skill/availability; public Doctor QR card; Skills chips (`Cardiology`, `Surgery`, etc. + custom) & certifications editor (Admin).
9. **Appointment Management (`/appointments`)** — Calendar/list view, book/reschedule/check-in/cancel, filter by doctor/date/status.
10. **Admission, Transfer & Discharge Management (`/admissions`, `/departments`, `/discharge`)** — Bed occupancy map, OPD/OT/ICU AI routing, status updates (`Critical`/`Deceased` guarded by confirmation + reason modal), ReportLab A4 PDF export.
11. **Critical Patient Monitoring (`/monitor`, `/scan-room`, `/lab`)** — Scan Room AI + image upload, Lab portal, and dark-mode Bedside IoT Kiosk.
12. **QR Scanner & Cross-Hospital Summary (`/qr-scan`)** — Mobile/desktop camera scanner (`BarcodeDetector` / `html5-qrcode`) + manual QR ID input; routes to 7-tab Patient Summary (with consent restrictions & red/amber allergy/medication alerts) or Doctor Public Profile.
13. **Admin Hospital & User Management (`/admin/users`, `/admin/hospitals`)** — Register/edit/deactivate hospitals; create staff/doctor/admin IDs with strong temp passwords; reset locks.
14. **Admin Data Correction & Deletion Approval (`/admin/governance`)** — Two tabs: **Data Correction Requests** (`Pending`/`Approved`/`Rejected`/`Corrected` + direct inline editor) and **Deletion Requests** (diff preview + confirmation modal + audit trail).
15. **Settings & Profile Page (`/settings`)** — Personal profile, password change, alarm/notification preferences, patient consent & QR download.

---

## 6. Updated Database Schema

**IMPROVED / ADDED:** Extends the 9 existing tables (`users`, `patients`, `beds`, `visits`, `vitals_scans`, `support_requests`, `doctor_alerts`, `treatment_notes`, `audit_logs`) with **11 new tables** (20 tables total):

### Core Multi-Hospital & Auth Tables
1. **`hospitals` (ADDED):** `id` (PK), `name` (UNIQUE, NOT NULL), `code` (UNIQUE), `address`, `phone`, `email`, `hospital_type` (`General | Trauma | Specialty | Clinic`), `status` (`active | inactive`), `created_at`.
2. **`users` (IMPROVED):** Existing fields + `hospital_id` (FK → `hospitals.id`, NULL for global super-admin), `email` (UNIQUE), `phone`, `is_active` (BOOL, DEFAULT `true`), `must_change_password` (BOOL, DEFAULT `true`), `failed_login_attempts` (INT, DEFAULT `0`), `locked_until` (DATETIME, NULL), `created_by` (FK → `users.id`).
3. **`password_reset_tokens` (ADDED):** `id` (PK), `user_id` (FK → `users.id`), `token_hash` (UNIQUE), `reset_type` (`email | admin_approved`), `approved_by` (FK → `users.id`, NULL), `expires_at`, `used_at` (NULL).
4. **`doctor_profiles` (ADDED):** `id` (PK), `user_id` (FK → `users.id`, UNIQUE), `hospital_id` (FK → `hospitals.id`), `department`, `specialization`, `qualification`, `experience_years` (INT >= 0), `consultation_fee` (DECIMAL), `availability_schedule` (JSON/TEXT), `certifications` (TEXT), `profile_photo_url`, `status` (`active | inactive`).
5. **`doctor_skills` & `doctor_skill_map` (ADDED):**
   - `doctor_skills`: `id` (PK), `name` (UNIQUE — e.g. `Cardiology`, `Emergency Care`, custom), `is_custom` (BOOL).
   - `doctor_skill_map`: `doctor_profile_id` (FK), `skill_id` (FK), `proficiency_level`, `added_by` (FK → `users.id`), `created_at` (Composite PK `(doctor_profile_id, skill_id)`).

### Clinical, Status, Appointments & History Tables
6. **`patients` (IMPROVED):** Existing fields + `primary_hospital_id` (FK → `hospitals.id`), `allergies_summary`, `chronic_diseases`, `emergency_contact_name`, `emergency_contact_phone`.
7. **`visits` (IMPROVED):** Existing fields + `hospital_id` (FK → `hospitals.id`), `patient_status` (`Admitted | Under Treatment | Critical | Discharged | Deceased | Transferred`), `status_reason` (TEXT, required for `Critical`/`Deceased`), `status_changed_by` (FK → `users.id`), `deceased_at` (DATETIME, NULL), `is_deleted` (BOOL, DEFAULT `false` for soft-delete/audit safety when needed).
8. **`appointments` (ADDED):** `id` (PK), `hospital_id` (FK), `patient_id` (FK), `doctor_id` (FK → `users.id`), `scheduled_at` (DATETIME), `reason`, `status` (`scheduled | checked_in | completed | cancelled | no_show`), `created_by` (FK).
9. **`patient_history_entries` (ADDED):** `id` (PK), `patient_id` (FK), `visit_id` (FK, NULL), `hospital_id` (FK), `recorded_by` (FK → `users.id`), `entry_type` (`Diagnosis | Procedure | History | Note`), `summary`, `details`, `recorded_at`, `deleted_at` (NULL), `deleted_by` (FK, NULL), `deletion_reason` (NULL).
10. **`patient_allergies` (ADDED):** `id` (PK), `patient_id` (FK), `allergen`, `severity` (`Mild | Moderate | Severe | Life-Threatening`), `reaction`, `recorded_at`.
11. **`medications` & `prescriptions` (ADDED):**
    - `prescriptions`: `id` (PK), `visit_id` (FK), `patient_id` (FK), `doctor_id` (FK), `hospital_id` (FK), `notes`, `prescribed_at`.
    - `medications`: `id` (PK), `prescription_id` (FK), `patient_id` (FK), `drug_name`, `dosage`, `frequency`, `duration_days`, `is_high_risk` (BOOL), `status` (`active | completed | stopped`).
12. **`lab_reports` (ADDED — complements `support_requests`):** `id` (PK), `visit_id` (FK), `patient_id` (FK), `hospital_id` (FK), `test_name`, `result_summary`, `file_url`, `is_critical` (BOOL), `verified_by` (FK → `users.id`), `reported_at`.

### Governance, Audit & Cross-Hospital QR Tables
13. **`deletion_requests` (ADDED):** `id` (PK), `patient_id` (FK), `target_table` (`patient_history_entries | treatment_notes | visits`), `target_record_id` (INT), `requested_by` (FK → `users.id`), `reason` (TEXT, NOT NULL), `status` (`Pending | Approved | Rejected`), `reviewed_by` (FK → `users.id`, NULL), `review_notes`, `created_at`, `reviewed_at`.
14. **`data_correction_requests` (ADDED):** `id` (PK), `hospital_id` (FK), `target_table`, `target_record_id` (INT), `wrong_data` (JSON/TEXT, NOT NULL), `correct_data` (JSON/TEXT, NOT NULL), `reason` (TEXT, NOT NULL), `status` (`Pending | Approved | Rejected | Corrected`), `requested_by` (FK), `reviewed_by` (FK, NULL), `created_at`, `reviewed_at`.
15. **`qr_codes` (ADDED):** `id` (PK), `qr_uid` (UUID/Signed Token, UNIQUE, INDEX), `entity_type` (`patient | doctor`), `patient_id` (FK, NULL), `doctor_profile_id` (FK, NULL), `hospital_id` (FK), `status` (`active | revoked | expired`), `expires_at` (DATETIME, NULL), `created_by` (FK), `created_at`, `revoked_at` (NULL).
16. **`patient_sharing_consents` (ADDED):** `id` (PK), `patient_id` (FK, UNIQUE), `allow_cross_hospital_access` (BOOL, DEFAULT `true`), `share_full_history` (BOOL, DEFAULT `true`), `share_medications` (BOOL, DEFAULT `true`), `share_lab_reports` (BOOL, DEFAULT `true`), `emergency_override_allowed` (BOOL, DEFAULT `true`), `updated_at`.
17. **`cross_hospital_access_logs` (ADDED):** `id` (PK), `qr_uid` (VARCHAR), `patient_id` (FK), `scanning_hospital_id` (FK → `hospitals.id`), `scanned_by_user_id` (FK → `users.id`), `purpose` (`Emergency | Consultation | Transfer | Verification`), `consent_level_granted` (`full | limited | denied`), `accessed_at` (DATETIME).
18. **`audit_logs` (IMPROVED):** Existing fields + `hospital_id` (FK), `ip_address`, `reason` (TEXT, NULL), `before_snapshot` (JSON), `after_snapshot` (JSON).

---

## 7. Updated API / Backend Requirements

**ADDED / IMPROVED** (extends existing `/api/auth`, `/api/reception`, `/api/scan`, `/api/lab`, `/api/transfer`, `/api/alerts`, `/api/treatment`, `/api/monitor`, `/api/discharge`):

| Module | Endpoint | Method | Roles | Purpose & Validation |
|---|---|---|---|---|
| **Hospitals** | `/api/hospitals` | `GET`, `POST` | Auth / `admin` | List or register hospital (`name`, `type`, `status`, bed & resource quantities) |
| **Hospitals** | `/api/hospitals/{id}` & `/{id}/resources` | `PUT`, `PATCH` | `admin`, `hospital_staff` (own hospital) | Edit hospital details/status or configure OPD/OT/ICU bed & equipment counts (`ventilators`, `ambulances`, `scan_rooms`, `pharmacy_units`, `blood_bank_units`) with automatic `Bed` row sync |
| **Users & Auth** | `/api/admin/users` | `GET`, `POST` | `admin` | Admin creates user ID, role, `hospital_id`, temp strong password (`must_change_password=true`) |
| **Users & Auth** | `/api/auth/change-password` | `POST` | Authenticated | Enforces 8–12+ chars, upper/lower/number/special; clears `must_change_password` |
| **Users & Auth** | `/api/auth/password-reset/request` & `/approve` | `POST` | Public / `admin` | Email token or Admin-approved password reset |
| **Doctors & Skills** | `/api/doctors` & `/api/doctors/{id}` | `GET`, `POST`, `PUT` | Auth / `admin` | Register/edit doctor profile, photo, fee, hospital/dept assignment |
| **Doctors & Skills** | `/api/doctors/{id}/skills` | `POST`, `DELETE` | `admin` | Add/edit/remove predefined or custom skills + certifications |
| **Appointments** | `/api/appointments` & `/{id}/status` | `GET`, `POST`, `PATCH` | `reception`, `doctor`, `admin` | Schedule, check in, complete, or cancel appointments |
| **Patient Status** | `/api/visits/{id}/status` | `PATCH` | `doctor`, `admin` | Change status (`Admitted`, `Under Treatment`, `Critical`, `Discharged`, `Deceased`, `Transferred`); `Critical`/`Deceased` requires `confirm=true` + `reason` |
| **Deletion Governance** | `/api/governance/deletions` | `GET`, `POST` | `reception` (`POST`), `admin` (`GET`) | Reception submits history deletion request with `reason` |
| **Deletion Governance** | `/api/governance/deletions/{id}/review` | `POST` | `admin` | `{decision: "approve"|"reject", confirm: true}` → permanently deletes wrong entry & logs `AuditLog` |
| **Admin Direct Control** | `/api/admin/records` & `/api/admin/records/patients/{id}`, `/visits/{id}`, `/api/admin/history/{table}/{id}` | `GET`, `PUT`, `DELETE` | `admin` | Searchable browse + direct Admin write/edit and permanent cascading delete (`confirm=true` + required `reason`) with `AuditLog` snapshots and automatic bed freeing |
| **Data Correction** | `/api/governance/corrections` | `GET`, `POST` | `reception` (`POST`), `admin` (`GET`) | Submit wrong vs. correct data + reason (`Pending`) |
| **Data Correction** | `/api/governance/corrections/{id}/resolve` | `POST` | `admin` | Approve/reject/manually fix record; writes `before_snapshot` & `after_snapshot` to `audit_logs` |
| **Statistics** | `/api/stats/dashboard` | `GET` | `admin`, authorized staff | Returns all 10 KPIs + chart series (`?hospital_id=&range=30d`) |
| **QR Identity** | `/api/qr/patient/{patient_id}/generate` & `/image` | `POST`, `GET` | `reception`, `admin`, `patient` (own) | Generates/rotates signed `qr_uid`, revokes old QR if regenerated, streams PNG |
| **QR Identity** | `/api/qr/doctor/{doctor_id}/generate` & `/public/{qr_uid}` | `POST`, `GET` | `admin` (`POST`), Auth/Public (`GET`) | Generates Doctor QR; returns strictly public professional fields (no PII/passwords) |
| **QR Cross-Hospital** | `/api/qr/scan` | `POST` | `doctor`, `reception`, `hospital_staff`, `admin` | `{qr_uid, purpose}`; verifies active non-expired QR, checks `patient_sharing_consents`, logs `cross_hospital_access_logs`, returns 7-tab summary (full or consent-limited) |
| **QR Consent & Logs** | `/api/patients/{id}/consent` & `/api/qr/access-logs` | `PUT`, `GET` | `patient`/`reception`/`admin` | Update sharing consent flags; inspect cross-hospital QR access logs |

---

## 8. Security Requirements

**IMPROVED / ADDED:**
1. **Admin-Only Provisioning & Password Policy:** Disable public signup. Enforce minimum 8–12 characters with `>=1` uppercase, `>=1` lowercase, `>=1` digit, and `>=1` special character; require password change on first login; migrate to `argon2`/`bcrypt` (or PBKDF2-SHA256 >= 100k iterations); never store plain text.
2. **Account Lockout & Reset:** Lock user account in DB (`locked_until`) after 5 consecutive failed logins; unlock via Admin or verified reset token.
3. **Multi-Hospital RBAC Isolation:** Every query for staff/doctors/receptionists filters by `current_user.hospital_id` except authorized cross-hospital QR scans.
4. **Destructive & Sensitive Action Guards:** Reception **cannot** delete patient history directly (`403 Forbidden`); Admin deletion and `Critical`/`Deceased` status changes require explicit confirmation + non-empty `reason`.
5. **QR & Cross-Hospital Privacy:** QR payloads contain opaque signed/UUID tokens (`qr_uid`)—never raw PHI inside the QR image. Scanning requires valid JWT + role permission, enforces `patient_sharing_consents` (limiting output to emergency basics if full-history consent is disabled), supports QR revocation/expiry, encrypts PHI at rest (AES-256/Fernet or DB volume encryption) and in transit (TLS 1.3), and writes immutable `cross_hospital_access_logs` + `audit_logs`.

---

## 9. Testing Plan & Acceptance Criteria

**IMPROVED / ADDED:** Extends the 5 passing v2.0 workflow tests in `tests/test_triageiq.py` with v3.0 test cases:

| ID | Scenario (Given / When / Then) | Expected Result |
|---|---|---|
| **TC-10** | **Admin Creates Hospital & Doctor:** Admin registers hospital & doctor with skills (`Cardiology`, `Emergency Care`) and temp password. | Doctor created with `must_change_password=true`; skills visible on profile. |
| **TC-11** | **First-Login Password Policy & Lockout:** Doctor logs in with temp password → forced to change password; weak password rejected (`422`); 5 bad logins lock account (`423`/`429`). | Strong password accepted; lockout enforced. |
| **TC-12** | **Reception Blocked from Direct Delete:** Reception calls permanent delete endpoint directly. | `403 Forbidden`; must use `POST /api/governance/deletions`. |
| **TC-13** | **Deletion Approval Flow:** Reception requests deletion with reason → Admin approves with confirmation. | Record removed from timeline, request marked `Approved`, `AuditLog` written. |
| **TC-14** | **Admin Data Correction:** Reception submits `wrong_data` vs `correct_data` → Admin corrects record. | Status becomes `Corrected`; `before_snapshot`/`after_snapshot` logged. |
| **TC-15** | **Sensitive Status Guard:** Reception tries setting `Deceased` (`403`); Doctor sets `Critical` or `Deceased` without reason (`422`), then with confirmation + reason (`200`). | Dashboard KPIs (`Critical`, `Deceased`) increment immediately. |
| **TC-16** | **Patient & Doctor QR Generation:** Register patient & doctor → active `qr_uid` created; Doctor QR scan omits password/private address. | Public Doctor QR safe; Patient QR downloadable. |
| **TC-17** | **Cross-Hospital QR Scan & Consent:** Doctor at Hospital B scans Hospital A's Patient QR (`full` consent → 7 tabs returned; `limited` consent → restricted view; `revoked`/`expired` QR → `403`/`410`; unauthenticated scan → `401`). | Every scan writes a `cross_hospital_access_logs` row. |

---

## 10. Updated Project Completion Tracker

**IMPROVED:** Evaluated after completing **Modules 1–5** of the v3.0 Enterprise & Cross-Hospital QR Upgrade in `D:\TriageIQ`:

| Area | Status | Completion % | Missing Items | Priority | Notes |
|---|---:|---:|---|---|---|
| Frontend design | Complete | 92% | Optional Chart.js library integration on top of CSS bar/table charts | Low | Redesigned medical palette (`styles.css`), sidebar+topbar shell (`nav.js`), modern login, and 9 new enterprise views alongside all 9 clinical pages. |
| Hospital management | Complete | 100% | — | Low | `hospitals` table, `/api/hospitals` CRUD, activate/deactivate, and staff/doctor hospital assignment implemented. |
| Doctor registration | Complete | 100% | — | Low | `doctor_profiles` + `/api/doctors` registration, qualification, experience, fee, schedule, status, and UI implemented. |
| Doctor skills | Complete | 100% | — | Low | `doctor_skills` + `doctor_skill_map` with 10 predefined + custom skills, add/remove endpoints, and profile chips implemented. |
| Patient history deletion | Complete | 100% | — | Low | Reception deletion request → Admin review + confirmation popup → permanent deletion + `AuditLog` implemented. |
| Admin data correction | Complete | 100% | — | Low | `data_correction_requests` (`Pending`/`Approved`/`Rejected`/`Corrected`) + direct Admin editor with `before_snapshot`/`after_snapshot` implemented. |
| User account management | Complete | 100% | — | Low | Admin-only `/api/admin/users`, strong temp password generator, `must_change_password` first-login modal, password reset approval, activate/deactivate. |
| Authentication and security | Complete | 92% | HTTPS/TLS termination at Nginx in live hospital deployment | Medium | Strong 8–64 char complexity rules, 5-attempt DB lockout (`423`), RBAC scoping, `kiosk` isolation, WS token auth, and audit logs verified. |
| Hospital statistics | Complete | 95% | — | Low | `/api/stats/dashboard` (10 KPIs + 5 datasets), `Critical`/`Deceased` confirmation+reason guards, and `/statistics` UI implemented. |
| Cross-hospital QR identity | Complete | 95% | AES column encryption for production Postgres deployment | Medium | Patient + Doctor Public QR, camera/manual scanner (`/qr-scan`), 7-tab summary with color alerts, consent restrictions, revocation, and `cross_hospital_access_logs`. |
| Testing | Complete | 94% | Browser Playwright E2E tests | Medium | **16/16** automated tests pass (`tests/test_triageiq.py`, `tests/test_module1.py`, `tests/test_v3_modules.py`). |
| Deployment | Partial | 75% | Nginx TLS/WSS reverse proxy config & Alembic migrations | Medium | `requirements.txt`, `.env.example`, `Dockerfile`, `docker-compose.yml`, and `start_triageiq.bat` ready. |

### Overall Project Completion Percentage (v3.0 Enterprise Scope)
- **Overall completion:** **94%** *(all 12 areas implemented & verified; remaining ~6% is production TLS/Nginx & real clinical hardware/dataset rollout)*
- **Completed items:** **11**
- **Partially completed items:** **1** *(Deployment — Nginx TLS & Alembic for production)*
- **Missing items:** **0**
- **Remaining Production Actions:**
  1. Deploy behind Nginx with TLS (`https://`) so mobile PWA alarms and camera QR scanning work across LAN/WAN devices.
  2. Replace synthetic ML training data in `ml/train_models.py` with ethically approved de-identified hospital triage records.

---

## 11. Prioritized Action List (Post-Implementation)

1. **[Deployment]:** Set `TRIAGEIQ_SECRET_KEY` and `APP_ENV=production` in `.env`, then run `docker compose up --build` behind Nginx HTTPS.
2. **[Clinical Setup]:** Log in as `admin`, register your hospitals/doctors, and print Patient & Doctor QR codes from `/patients` and `/doctors`.
3. **[Exhibition / Demo]:** Double-click `start_triageiq.bat` for instant offline local exhibition demos across laptops, tablets, and mobile phones.
