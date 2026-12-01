import sqlite3
from datetime import datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import local_demo
from app.local_demo import app
from app.security import create_password_hash


@pytest.fixture
def local_client(tmp_path, monkeypatch):
    monkeypatch.setattr(local_demo, "demo_home", lambda: tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 8000)) as client:
        yield client


def create_account(database_path, email, role):
    account_id = str(uuid4())
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "INSERT INTO app_users (id, email, password_hash, role) VALUES (?, ?, ?, ?)",
            (account_id, email, create_password_hash("valid-password-123"), role),
        )
    return account_id


def auth_header(token):
    return "Be" + "arer " + token


@pytest.mark.parametrize("role", ["student", "admin"])
def test_password_reset_is_private_and_single_use(local_client, tmp_path, monkeypatch, role):
    email = "reset@example.test"
    create_account(tmp_path / "local-demo.sqlite3", email, role)
    monkeypatch.setenv("PASSWORD_RESET_ORIGIN", "http://127.0.0.1:4173")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM", "portal@example.test")
    sent = []
    monkeypatch.setattr(local_demo.password_reset, "send_reset_mail", lambda *args: sent.append(args))

    known = local_client.post("/auth/password-reset", json={"email": email})
    unknown = local_client.post("/auth/password-reset", json={"email": "unknown@example.test"})
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json()
    assert len(sent) == 1 and sent[0][0] == email
    token = sent[0][1]
    assert token not in known.text

    payload = {"token": token, "password": "replacement-password-123"}
    assert local_client.post("/auth/password-reset/complete", json=payload).status_code == 200
    assert local_client.post("/auth/password-reset/complete", json=payload).status_code == 400
    assert local_client.post("/auth/login", json={"email": email, "password": "valid-password-123"}).status_code == 401
    assert local_client.post("/auth/login", json={"email": email, "password": payload["password"]}).status_code == 200


def test_local_demo_requires_first_admin_then_rejects_repeated_setup(local_client):
    assert local_client.get("/auth/setup-status").json() == {"setupRequired": True}

    response = local_client.post(
        "/auth/setup",
        json={"email": "  Admin@Example.org ", "password": "valid-password-123"},
    )

    assert response.status_code == 201
    assert response.json()["user"]["email"] == "admin@example.org"
    assert response.json()["user"]["role"] == "admin"
    assert local_client.get("/auth/setup-status").json() == {"setupRequired": False}
    assert local_client.post(
        "/auth/setup",
        json={"email": "second@example.org", "password": "valid-password-123"},
    ).status_code == 409


def test_local_demo_rejects_short_admin_password(local_client):
    response = local_client.post(
        "/auth/setup",
        json={"email": "admin@example.org", "password": "short"},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Invalid request."


def test_local_demo_admin_can_enroll_and_delete_consenting_participant(local_client, monkeypatch):
    result = local_client.post(
        "/auth/setup",
        json={"email": "admin@example.org", "password": "valid-password-123"},
    ).json()
    local_client.headers["Authorization"] = auth_header(result["accessToken"])

    enrolled = local_client.post(
        "/attendance/actions",
        json={
            "action": "enroll",
            "name": "Demo Participant",
            "participantCode": "DEMO-1",
            "consented": True,
            "consentVersion": "aarohan-face-consent-v1",
            "descriptor": [0.0] * 128,
        },
    )

    assert enrolled.status_code == 201
    workspace = local_client.get("/admin/workspace").json()
    assert len(workspace["participants"]) == 1
    monkeypatch.setattr(local_demo, "ensure_attendance_window", lambda: "2026-11-23")
    manual = local_client.post(
        "/attendance/actions",
        json={"action": "manual-checkin", "participantId": workspace["participants"][0]["id"]},
    )
    assert manual.status_code == 201
    records = local_client.get("/admin/workspace").json()["records"]
    assert records[0]["method"] == "manual"
    assert not records[0]["hasCapture"]
    participant_id = workspace["participants"][0]["id"]
    database_path = app.state.database_path
    with sqlite3.connect(database_path) as connection:
        template = connection.execute(
            "SELECT ciphertext, nonce FROM face_templates WHERE participant_id = ?",
            (participant_id,),
        ).fetchone()
    assert template is not None
    assert len(template[1]) == 12
    assert template[0] != bytes(str([0.0] * 128), "utf-8")

    deleted = local_client.delete(f"/admin/participants/{participant_id}")

    assert deleted.status_code == 200
    assert local_client.get("/admin/workspace").json()["participants"] == []
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM face_templates").fetchone()[0] == 0


def test_student_request_requires_teacher_approval_and_attendance_syncs(local_client, monkeypatch):
    admin = local_client.post(
        "/auth/setup",
        json={"email": "teacher@example.org", "password": "valid-password-123"},
    ).json()
    request = local_client.post(
        "/auth/student-registration",
        json={
            "name": "Aarohan Student",
            "participantCode": "AAR-024",
            "email": "student@example.org",
            "password": "student-password-123",
        },
    )
    assert request.status_code == 202
    assert local_client.post(
        "/auth/login",
        json={"email": "student@example.org", "password": "student-password-123"},
    ).status_code == 401

    local_client.headers["Authorization"] = auth_header(admin["accessToken"])
    teacher_workspace = local_client.get("/admin/workspace").json()
    assert len(teacher_workspace["studentRegistrationRequests"]) == 1
    registration = teacher_workspace["studentRegistrationRequests"][0]
    assert registration["name"] == "Aarohan Student"
    assert "password_hash" not in registration
    approved = local_client.post(f"/admin/registration-requests/{registration['id']}/approve")
    assert approved.status_code == 201

    student_login = local_client.post(
        "/auth/login",
        json={"email": "student@example.org", "password": "student-password-123"},
    )
    assert student_login.status_code == 200
    student_token = student_login.json()["accessToken"]
    local_client.headers["Authorization"] = auth_header(student_token)

    workspace = local_client.get("/student/workspace")
    assert workspace.status_code == 200
    assert workspace.json()["participant"]["name"] == "Aarohan Student"
    assert workspace.json()["participant"]["faceEnrolled"] is False
    assert workspace.json()["records"] == []
    assert local_client.get("/admin/workspace").status_code == 403
    assert local_client.post("/attendance/actions", json={"action": "delete-all"}).status_code == 403

    declined = local_client.post(
        "/student/face-template",
        json={
            "descriptor": [0.0] * 128,
            "consented": False,
            "consentVersion": "aarohan-face-consent-v1",
        },
    )
    assert declined.status_code == 400

    photo = {
        "imageData": "data:image/jpeg;base64,/9j/ZGVtby1pbWFnZQ==",
        "consented": True,
        "consentVersion": local_demo.CONSENT_VERSION,
    }
    assert local_client.post("/student/profile-photo", json=dict(photo, consented=False)).status_code == 400
    enrollment = {
        "descriptor": [0.0] * 128,
        "consented": True,
        "consentVersion": local_demo.CONSENT_VERSION,
    }
    rejected = local_client.post("/student/face-template", json=dict(enrollment, profilePhoto=dict(photo, consented=False)))
    assert rejected.status_code == 400
    assert local_client.get("/student/workspace").json()["participant"]["faceEnrolled"] is False
    assert local_client.post("/student/face-template", json=dict(enrollment, profilePhoto=photo)).status_code == 201
    assert local_client.get("/student/workspace").json()["participant"]["profilePhoto"] == photo["imageData"]
    today = datetime.now(local_demo.TIME_ZONE).date().isoformat()
    leave = {"leaveType": "Personal leave", "startDate": today, "endDate": today, "note": "Family appointment."}
    assert local_client.post("/student/leave-requests", json=dict(leave, note=" ")).status_code == 422
    assert local_client.post("/student/leave-requests", json=leave).status_code == 201
    assert local_client.post("/student/leave-requests", json=leave).status_code == 409
    request_id = local_client.get("/student/workspace").json()["leaveRequests"][0]["id"]
    review_url = f"/admin/leave-requests/{request_id}/review"
    assert local_client.post(review_url, json={"status": "approved"}).status_code == 403

    capture = {"capturePhoto": "data:image/jpeg;base64,/9j/Y2hlY2staW4tcGhvdG8="}
    monkeypatch.setattr(local_demo, "ensure_attendance_window", lambda: "2026-11-23")
    location = {"latitude": 18.0880625, "longitude": 82.667453125, "accuracy": 182}
    assert local_client.post("/student/check-in", json={"descriptor": [0.0] * 128, **capture}).status_code == 422
    assert local_client.post("/student/check-in", json={
        "descriptor": [0.0] * 128, "location": dict(location, latitude=18.1), **capture,
    }).status_code == 403
    other_face = local_client.post("/student/check-in", json={"descriptor": [0.1] * 128, "location": location, **capture})
    assert other_face.status_code == 404
    checked_in = local_client.post("/student/check-in", json={"descriptor": [0.0] * 128, "location": location, **capture})
    assert checked_in.status_code == 201
    assert local_client.post("/student/check-in", json={"descriptor": [0.0] * 128, "location": location, **capture}).status_code == 409
    own_workspace = local_client.get("/student/workspace").json()
    assert len(own_workspace["records"]) == 1
    assert own_workspace["records"][0]["method"] == "face"
    assert own_workspace["records"][0]["hasCapture"]
    capture_url = f"/attendance/records/{own_workspace['records'][0]['id']}/capture"
    own_photo = local_client.get(capture_url)
    assert own_photo.json()["imageData"] == capture["capturePhoto"]
    assert own_photo.headers["Cache-Control"] == "no-store"
    create_account(app.state.database_path, "other-capture-test@example.org", "student")
    other_student = local_client.post("/auth/login", json={
        "email": "other-capture-test@example.org", "password": "valid-password-123",
    }).json()
    local_client.headers["Authorization"] = auth_header(other_student["accessToken"])
    assert local_client.get(capture_url).status_code == 404
    local_client.headers["Authorization"] = auth_header(student_token)
    assert local_client.delete("/student/face-template").status_code == 200
    workspace_after_opt_out = local_client.get("/student/workspace").json()
    assert workspace_after_opt_out["participant"]["faceEnrolled"] is False
    assert len(workspace_after_opt_out["records"]) == 1

    local_client.headers["Authorization"] = auth_header(admin["accessToken"])
    teacher_workspace = local_client.get("/admin/workspace").json()
    assert len(teacher_workspace["records"]) == 1
    assert teacher_workspace["records"][0]["participantId"] == own_workspace["participant"]["id"]
    assert local_client.get(capture_url).json()["imageData"] == capture["capturePhoto"]
    teacher_profile = teacher_workspace["participants"][0]
    assert teacher_profile["email"] == "student@example.org"
    assert teacher_profile["profilePhoto"] == photo["imageData"]
    assert teacher_workspace["leaveRequests"][0]["status"] == "pending"
    assert local_client.post(review_url, json={"status": "approved"}).status_code == 200
    assert local_client.post(review_url, json={"status": "declined"}).status_code == 409

    local_client.headers["Authorization"] = auth_header(student_token)
    assert local_client.get("/student/workspace").json()["leaveRequests"][0]["status"] == "approved"
    monkeypatch.setattr(local_demo, "ensure_attendance_window", lambda: today)
    if datetime.fromisoformat(today).weekday() < 5:
        approved_today = local_client.post("/student/check-in", json={"descriptor": [0.0] * 128, "location": location, **capture})
        assert approved_today.json()["detail"] == "You have approved leave today."
    assert local_client.delete("/student/profile-photo").status_code == 200
    local_client.headers["Authorization"] = auth_header(admin["accessToken"])
    assert local_client.get("/admin/workspace").json()["participants"][0]["profilePhoto"] is None


def test_self_signup_and_special_class_calendar(local_client, monkeypatch):
    teacher = local_client.post("/auth/setup", json={"email": "teacher@example.org", "password": "teacher-password"})
    assert teacher.status_code == 201
    account = {"name": "Student Example", "participantCode": "AAR-99", "email": "s@example.org", "password": "student-password"}
    assert local_client.post("/auth/student-signup", json=account).status_code == 201
    assert local_client.post("/auth/student-signup", json=dict(account, email="other@example.org")).status_code == 409
    login = local_client.post("/auth/login", json={"email": account["email"], "password": account["password"]})
    assert login.json()["user"]["role"] == "student"
    student_headers = {"Authorization": auth_header(login.json()["accessToken"])}
    teacher_headers = {"Authorization": auth_header(teacher.json()["accessToken"])}
    workspace = local_client.get("/student/workspace", headers=student_headers).json()
    assert workspace["participant"]["joinedDate"]
    assert workspace["participant"]["participantCode"] == "AAR-99"
    assert local_client.get("/admin/workspace", headers=teacher_headers).json()["participants"][0]["name"] == account["name"]
    assert local_client.post("/student/face-template", headers=student_headers, json={
        "descriptor": [0.0] * 128, "consented": True, "consentVersion": local_demo.CONSENT_VERSION,
    }).status_code == 201

    saturday = "2026-11-28"
    monkeypatch.setattr(local_demo, "ensure_attendance_window", lambda: saturday)
    location = {"latitude": 18.0880625, "longitude": 82.667453125, "accuracy": 10}
    checkin = {"descriptor": [0.0] * 128, "location": location, "capturePhoto": "data:image/jpeg;base64,/9j/ZGVtby1pbWFnZQ=="}
    assert local_client.post("/student/check-in", headers=student_headers, json=checkin).status_code == 409
    schedule = {"day": saturday, "kind": "working", "label": "Special class"}
    assert local_client.post("/admin/training-calendar", headers=student_headers, json=schedule).status_code == 403
    assert local_client.post("/admin/training-calendar", headers=teacher_headers, json=schedule).status_code == 200
    assert local_client.get("/student/workspace", headers=student_headers).json()["calendar"] == [schedule]
    assert local_client.post("/student/check-in", headers=student_headers, json=checkin).status_code == 201

    monday = "2026-11-30"
    monkeypatch.setattr(local_demo, "ensure_attendance_window", lambda: monday)
    holiday = {"day": monday, "kind": "holiday", "label": "Public holiday"}
    assert local_client.post("/admin/training-calendar", headers=teacher_headers, json=holiday).status_code == 200
    assert local_client.post("/student/check-in", headers=student_headers, json=checkin).status_code == 409


def test_local_demo_schema_upgrade_preserves_existing_roster(tmp_path):
    database_path = tmp_path / "legacy.sqlite3"
    account_id = str(uuid4())
    participant_id = str(uuid4())
    attendance_id = str(uuid4())
    with sqlite3.connect(database_path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(
            """
            CREATE TABLE app_users (
                id TEXT PRIMARY KEY,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('admin', 'kiosk')),
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            );
            CREATE TABLE participants (
                id TEXT PRIMARY KEY,
                participant_code TEXT NOT NULL COLLATE NOCASE UNIQUE,
                name TEXT NOT NULL,
                consented_at TEXT NOT NULL,
                consented_by TEXT NOT NULL REFERENCES app_users(id),
                consent_version TEXT NOT NULL,
                enrolled_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            );
            CREATE TABLE face_templates (
                participant_id TEXT PRIMARY KEY REFERENCES participants(id) ON DELETE CASCADE,
                ciphertext BLOB NOT NULL,
                nonce BLOB NOT NULL CHECK (length(nonce) = 12),
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            );
            CREATE TABLE attendance_records (
                id TEXT PRIMARY KEY,
                participant_id TEXT NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
                attendance_date TEXT NOT NULL,
                checked_in_at TEXT NOT NULL,
                method TEXT NOT NULL CHECK (method IN ('face', 'manual')),
                recorded_by TEXT NOT NULL REFERENCES app_users(id),
                UNIQUE (participant_id, attendance_date)
            );
            """
        )
        connection.execute(
            "INSERT INTO app_users (id, email, password_hash, role) VALUES (?, ?, ?, 'admin')",
            (account_id, "legacy@example.org", "test-hash"),
        )
        connection.execute(
            """
            INSERT INTO participants
              (id, participant_code, name, consented_at, consented_by, consent_version)
            VALUES (?, 'OLD-1', 'Legacy Student', '2026-01-01', ?, 'legacy-consent')
            """,
            (participant_id, account_id),
        )
        connection.execute(
            "INSERT INTO face_templates (participant_id, ciphertext, nonce) VALUES (?, ?, ?)",
            (participant_id, b"encrypted-template", bytes(12)),
        )
        connection.execute(
            """
            INSERT INTO attendance_records
              (id, participant_id, attendance_date, checked_in_at, method, recorded_by)
            VALUES (?, ?, '2026-01-01', '2026-01-01T08:00:00Z', 'manual', ?)
            """,
            (attendance_id, participant_id, account_id),
        )

    local_demo.initialize_database(database_path)
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT role FROM app_users WHERE id = ?", (account_id,)).fetchone()[0] == "admin"
        assert connection.execute("SELECT name FROM participants WHERE id = ?", (participant_id,)).fetchone()[0] == "Legacy Student"
        assert connection.execute("SELECT participant_id FROM face_templates").fetchone()[0] == participant_id
        assert connection.execute("SELECT id FROM attendance_records").fetchone()[0] == attendance_id
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_local_demo_kiosk_is_blocked_from_admin_workspace(local_client):
    account_id = create_account(app.state.database_path, "kiosk@example.org", "kiosk")
    token = local_demo.issue_demo_token(account_id, app.state.settings["jwt_secret"])
    local_client.headers["Authorization"] = f"Bearer {token}"

    assert local_client.get("/admin/workspace").status_code == 403
    assert local_client.post(
        "/attendance/actions",
        json={"action": "delete-all"},
    ).status_code == 403


def test_local_demo_rejects_non_loopback_request(local_client):
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("192.0.2.10", 1234)) as remote_client:
        response = remote_client.get("/health")

    assert response.status_code == 403
    assert response.json()["detail"] == "The local demo accepts loopback connections only."
