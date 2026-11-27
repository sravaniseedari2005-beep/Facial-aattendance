from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app, get_connection
from app.security import issue_access_token


class Result:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.rowcount = len(self.rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class FakeConnection:
    def __init__(self, user):
        self.user = user

    def execute(self, query, _params=()):
        if "FROM public.app_users" in query:
            return Result([self.user])
        return Result()


@pytest.fixture
def api_client():
    secret = "test-signing-key-that-is-at-least-32-bytes"
    user_id = uuid4()
    user = {"id": user_id, "email": "staff@example.org", "role": "kiosk"}
    connection = FakeConnection(user)

    app.state.settings = {
        "jwt_secret": secret,
        "app_origins": ("https://attendance.example.org",),
    }

    def connection_override():
        yield connection

    app.dependency_overrides[get_connection] = connection_override
    client = TestClient(app)
    client.headers.update({
        "Authorization": f"Bearer {issue_access_token(user_id, secret)}",
        "Origin": "https://attendance.example.org",
    })
    try:
        yield client
    finally:
        client.close()
        app.dependency_overrides.clear()


def test_kiosk_cannot_read_admin_workspace(api_client):
    response = api_client.get("/admin/workspace")

    assert response.status_code == 403
    assert response.json()["detail"] == "Administrator access is required."


def test_postgres_api_disables_public_first_admin_setup(api_client):
    response = api_client.get("/auth/setup-status")

    assert response.status_code == 200
    assert response.json() == {"setupRequired": False}


def test_kiosk_cannot_use_staff_assisted_checkin(api_client):
    response = api_client.post(
        "/attendance/actions",
        json={"action": "manual-checkin", "participantId": str(uuid4())},
    )

    assert response.status_code == 403


def test_kiosk_cannot_review_student_access_requests(api_client):
    response = api_client.post(f"/admin/registration-requests/{uuid4()}/approve")

    assert response.status_code == 403


def test_kiosk_cannot_read_student_workspace(api_client):
    response = api_client.get("/student/workspace")

    assert response.status_code == 403


def test_untrusted_browser_origin_is_rejected(api_client):
    response = api_client.get("/auth/me", headers={"Origin": "https://untrusted.example.org"})

    assert response.status_code == 403
