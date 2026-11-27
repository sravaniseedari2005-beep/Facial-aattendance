import base64
import ipaddress
import json
import logging
import os
import re
import secrets
import sqlite3
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import jwt
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pwdlib import PasswordHash
from sqlite3 import Connection

from app.schemas import (
    AttendanceAction,
    EmailRequest,
    LeaveReviewRequest,
    LoginRequest,
    NewPasswordRequest,
    StudentCheckInRequest,
    StudentFaceEnrollmentRequest,
    StudentLeaveRequest,
    StudentProfilePhotoRequest,
    StudentRegistrationRequest,
    TrainingCalendarRequest,
)
from app import password_reset
from app.attendance_capture import capture_data, encrypt_capture
from app.training import require_training_day, require_training_location
from app.security import (
    TOKEN_ISSUER,
    TOKEN_LIFETIME,
    create_password_hash,
    decode_profile_photo,
    decrypt_descriptor,
    encrypt_descriptor,
    euclidean_distance,
    is_attendance_time_open,
    validate_descriptor,
)

logger = logging.getLogger("aarohan.local_demo")
password_hash = PasswordHash.recommended()
bearer = HTTPBearer(auto_error=False)
CONSENT_VERSION = "aarohan-face-consent-v1"
MATCH_THRESHOLD = 0.48
TIME_ZONE = ZoneInfo("Asia/Kolkata")
EMAIL_PATTERN = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}$")
_dummy_password_hash = password_hash.hash("invalid-login-timing-only")


def demo_home() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise RuntimeError("LOCALAPPDATA is not available; the local demo requires Windows user storage.")
    return Path(local_app_data) / "AarohanAttendance"


def demo_secrets(home: Path) -> dict[str, Any]:
    secret_file = home / "local-demo-secrets.json"
    if secret_file.exists():
        try:
            values = json.loads(secret_file.read_text(encoding="utf-8"))
            encryption_key = base64.b64decode(values["encryption_key"], validate=True)
            jwt_secret = values["jwt_secret"]
            if len(encryption_key) == 32 and isinstance(jwt_secret, str) and len(jwt_secret) >= 32:
                return {"jwt_secret": jwt_secret, "encryption_key": encryption_key}
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            logger.exception("Could not read the local demo secrets file.")
            raise RuntimeError("Local demo keys could not be read. Back up or remove its local data folder to restart.")
        raise RuntimeError("Local demo keys are invalid. Back up or remove its local data folder to restart.")

    values = {
        "jwt_secret": secrets.token_urlsafe(48),
        "encryption_key": base64.b64encode(secrets.token_bytes(32)).decode("ascii"),
    }
    temporary = secret_file.with_suffix(".tmp")
    try:
        temporary.write_text(json.dumps(values), encoding="utf-8")
        try:
            temporary.chmod(0o600)
        except OSError:
            pass
        temporary.replace(secret_file)
    except OSError as error:
        logger.exception("Could not persist local demo keys.")
        raise RuntimeError("Could not securely initialize local demo keys.") from error
    return {
        "jwt_secret": values["jwt_secret"],
        "encryption_key": base64.b64decode(values["encryption_key"], validate=True),
    }


def initialize_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS app_users (
                id TEXT PRIMARY KEY,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('admin', 'kiosk', 'student')),
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            );
            CREATE TABLE IF NOT EXISTS participants (
                id TEXT PRIMARY KEY,
                participant_code TEXT NOT NULL COLLATE NOCASE UNIQUE,
                name TEXT NOT NULL,
                consented_at TEXT,
                consented_by TEXT REFERENCES app_users(id),
                consent_version TEXT,
                app_user_id TEXT UNIQUE REFERENCES app_users(id) ON DELETE CASCADE,
                enrolled_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            );
            CREATE TABLE IF NOT EXISTS face_templates (
                participant_id TEXT PRIMARY KEY REFERENCES participants(id) ON DELETE CASCADE,
                ciphertext BLOB NOT NULL,
                nonce BLOB NOT NULL CHECK (length(nonce) = 12),
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            );
            CREATE TABLE IF NOT EXISTS attendance_records (
                id TEXT PRIMARY KEY,
                participant_id TEXT NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
                attendance_date TEXT NOT NULL,
                checked_in_at TEXT NOT NULL,
                method TEXT NOT NULL CHECK (method IN ('face', 'manual')),
                recorded_by TEXT NOT NULL REFERENCES app_users(id),
                UNIQUE (participant_id, attendance_date)
            );
            CREATE INDEX IF NOT EXISTS attendance_records_date_idx
                ON attendance_records (attendance_date, checked_in_at DESC);
            CREATE TABLE IF NOT EXISTS student_registration_requests (
                id TEXT PRIMARY KEY,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                participant_code TEXT NOT NULL COLLATE NOCASE UNIQUE,
                name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            );
            """
        )
        _upgrade_local_schema(connection)
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS profile_photos (
                participant_id TEXT PRIMARY KEY REFERENCES participants(id) ON DELETE CASCADE,
                ciphertext BLOB NOT NULL,
                nonce BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS student_leave_requests (
                id TEXT PRIMARY KEY,
                participant_id TEXT NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
                leave_type TEXT NOT NULL,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                note TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            );
            CREATE INDEX IF NOT EXISTS student_leave_participant_idx
                ON student_leave_requests (participant_id, created_at);
            CREATE TABLE IF NOT EXISTS training_calendar (
                day TEXT PRIMARY KEY,
                kind TEXT NOT NULL CHECK (kind IN ('working', 'holiday')),
                label TEXT NOT NULL
            );
            """
        )
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            columns = {row[1] for row in connection.execute("PRAGMA table_info(attendance_records)")}
            for column in ("capture_ciphertext", "capture_nonce"):
                if column not in columns:
                    connection.execute(f"ALTER TABLE attendance_records ADD COLUMN {column} BLOB")
    finally:
        connection.close()


def _upgrade_local_schema(connection: sqlite3.Connection) -> None:
    user_sql = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'app_users'"
    ).fetchone()[0]
    participant_columns = {
        row[1] for row in connection.execute("PRAGMA table_info(participants)").fetchall()
    }
    if "'student'" in user_sql and "app_user_id" in participant_columns:
        return

    connection.execute("PRAGMA foreign_keys = OFF")
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """
            CREATE TABLE app_users_new (
                id TEXT PRIMARY KEY,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('admin', 'kiosk', 'student')),
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            )
            """
        )
        connection.execute(
            """
            INSERT INTO app_users_new (id, email, password_hash, role, is_active, created_at)
            SELECT id, email, password_hash, role, is_active, created_at FROM app_users
            """
        )
        connection.execute("DROP TABLE app_users")
        connection.execute("ALTER TABLE app_users_new RENAME TO app_users")
        connection.execute(
            """
            CREATE TABLE participants_new (
                id TEXT PRIMARY KEY,
                participant_code TEXT NOT NULL COLLATE NOCASE UNIQUE,
                name TEXT NOT NULL,
                consented_at TEXT,
                consented_by TEXT REFERENCES app_users(id),
                consent_version TEXT,
                app_user_id TEXT UNIQUE REFERENCES app_users(id) ON DELETE CASCADE,
                enrolled_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            )
            """
        )
        connection.execute(
            """
            INSERT INTO participants_new
              (id, participant_code, name, consented_at, consented_by,
               consent_version, enrolled_at, created_at)
            SELECT id, participant_code, name, consented_at, consented_by,
                   consent_version, enrolled_at, created_at
            FROM participants
            """
        )
        connection.execute("DROP TABLE participants")
        connection.execute("ALTER TABLE participants_new RENAME TO participants")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS student_registration_requests (
                id TEXT PRIMARY KEY,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                participant_code TEXT NOT NULL COLLATE NOCASE UNIQUE,
                name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            )
            """
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.execute("PRAGMA foreign_keys = ON")


def connect_database(request: Request):
    connection = sqlite3.connect(request.app.state.database_path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
    finally:
        connection.close()


ConnectionDep = Annotated[Connection, Depends(connect_database)]


@asynccontextmanager
async def lifespan(app: FastAPI):
    home = demo_home()
    home.mkdir(parents=True, exist_ok=True)
    database_path = home / "local-demo.sqlite3"
    initialize_database(database_path)
    app.state.settings = demo_secrets(home)
    app.state.database_path = database_path
    yield


app = FastAPI(
    title="Aarohan Local Demo API",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


@app.middleware("http")
async def local_only(request: Request, call_next):
    client_host = request.client.host if request.client else ""
    try:
        if not ipaddress.ip_address(client_host).is_loopback:
            return JSONResponse(status_code=403, content={"detail": "The local demo accepts loopback connections only."})
    except ValueError:
        return JSONResponse(status_code=403, content={"detail": "The local demo accepts loopback connections only."})

    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > 65_536:
        return JSONResponse(status_code=413, content={"detail": "Request is too large."})

    origin = request.headers.get("origin")
    allowed_origins = {
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
    }
    if origin:
        origin = origin.rstrip("/")
        if origin not in allowed_origins:
            return JSONResponse(status_code=403, content={"detail": "Origin is not allowed."})
        if request.method == "OPTIONS":
            return Response(
                status_code=204,
                headers={
                    "Access-Control-Allow-Origin": origin,
                    "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
                    "Access-Control-Allow-Headers": "Authorization, Content-Type",
                    "Access-Control-Max-Age": "600",
                    "Vary": "Origin",
                },
            )
    response = await call_next(request)
    if origin:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Frame-Options"] = "DENY"
    return response


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, _error: RequestValidationError):
    return JSONResponse(status_code=422, content={"detail": "Invalid request."})


class FirstAdminRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=12, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not EMAIL_PATTERN.fullmatch(normalized):
            raise ValueError("Enter a valid email address.")
        return normalized


def issue_demo_token(user_id: str, secret: str) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": user_id,
            "iss": TOKEN_ISSUER,
            "iat": now,
            "exp": now + TOKEN_LIFETIME,
        },
        secret,
        algorithm="HS256",
    )


def current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    connection: ConnectionDep,
) -> sqlite3.Row:
    if not credentials:
        raise HTTPException(status_code=401, detail="Sign in is required.")
    try:
        payload = jwt.decode(
            credentials.credentials,
            request.app.state.settings["jwt_secret"],
            algorithms=["HS256"],
            issuer=TOKEN_ISSUER,
        )
        user_id = str(UUID(payload["sub"]))
    except (jwt.InvalidTokenError, ValueError, KeyError):
        raise HTTPException(status_code=401, detail="Your session is invalid or expired.")
    user = connection.execute(
        "SELECT id, email, role FROM app_users WHERE id = ? AND is_active = 1",
        (user_id,),
    ).fetchone()
    if not user:
        raise HTTPException(status_code=401, detail="This account is inactive.")
    return user


UserDep = Annotated[sqlite3.Row, Depends(current_user)]


def require_admin(user: UserDep) -> sqlite3.Row:
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Administrator access is required.")
    return user


AdminDep = Annotated[sqlite3.Row, Depends(require_admin)]


def ensure_attendance_window() -> str:
    local_now = datetime.now(TIME_ZONE)
    if not is_attendance_time_open(local_now):
        raise HTTPException(
            status_code=422,
            detail="Check-in is available only from 1:30 PM through 4:00 PM Asia/Kolkata.",
        )
    return local_now.date().isoformat()


def valid_descriptor_or_400(value: list[float] | None) -> list[float]:
    try:
        return validate_descriptor(value)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.get("/health")
def health(connection: ConnectionDep):
    connection.execute("SELECT 1")
    return {"status": "ok", "mode": "local-demo"}


@app.get("/auth/setup-status")
def setup_status(connection: ConnectionDep):
    has_admin = connection.execute("SELECT 1 FROM app_users LIMIT 1").fetchone() is not None
    return {"setupRequired": not has_admin}


@app.post("/auth/setup", status_code=201)
def setup_first_admin(body: FirstAdminRequest, request: Request, connection: ConnectionDep):
    try:
        connection.execute("BEGIN IMMEDIATE")
        has_admin = connection.execute("SELECT 1 FROM app_users LIMIT 1").fetchone() is not None
        if has_admin:
            connection.rollback()
            raise HTTPException(status_code=409, detail="Local admin setup is already complete.")
        user_id = str(uuid4())
        connection.execute(
            """
            INSERT INTO app_users (id, email, password_hash, role)
            VALUES (?, ?, ?, 'admin')
            """,
            (user_id, body.email, create_password_hash(body.password)),
        )
        connection.commit()
    except Exception:
        if connection.in_transaction:
            connection.rollback()
        raise
    token = issue_demo_token(user_id, request.app.state.settings["jwt_secret"])
    return {
        "accessToken": token,
        "user": {"id": user_id, "email": body.email, "role": "admin"},
    }


@app.post("/auth/login")
def login(body: LoginRequest, request: Request, connection: ConnectionDep):
    user = connection.execute(
        "SELECT id, email, role, password_hash, is_active FROM app_users WHERE email = ?",
        (body.email,),
    ).fetchone()
    password_ok = password_hash.verify(
        body.password,
        user["password_hash"] if user else _dummy_password_hash,
    )
    if not user or not user["is_active"] or not password_ok:
        raise HTTPException(
            status_code=401,
            detail="Sign-in failed. Check your credentials or ask your administrator.",
        )
    token = issue_demo_token(user["id"], request.app.state.settings["jwt_secret"])
    return {
        "accessToken": token,
        "user": {"id": user["id"], "email": user["email"], "role": user["role"]},
    }


@app.post("/auth/password-reset", status_code=202)
def request_password_reset(body: EmailRequest, request: Request, background: BackgroundTasks, connection: ConnectionDep):
    origin = password_reset.reset_origin()
    user = connection.execute(
        "SELECT id, email, password_hash FROM app_users WHERE email = ? AND is_active", (body.email,)
    ).fetchone()
    if user:
        token = password_reset.issue_reset_token(user["id"], user["password_hash"], request.app.state.settings["jwt_secret"])
        background.add_task(password_reset.send_reset_mail, user["email"], token, origin)
    return {"message": password_reset.RESET_MESSAGE}


@app.post("/auth/password-reset/complete")
def complete_password_reset(body: NewPasswordRequest, request: Request, connection: ConnectionDep):
    user_id = str(password_reset.reset_subject(body.token))
    user = connection.execute("SELECT password_hash FROM app_users WHERE id = ? AND is_active", (user_id,)).fetchone()
    if not user:
        raise HTTPException(status_code=400, detail=password_reset.INVALID_LINK)
    old_hash = user["password_hash"]
    password_reset.verify_reset_token(body.token, old_hash, request.app.state.settings["jwt_secret"])
    with connection:
        updated = connection.execute(
            "UPDATE app_users SET password_hash = ? WHERE id = ? AND password_hash = ? AND is_active",
            (create_password_hash(body.password), user_id, old_hash),
        )
        if not updated.rowcount:
            raise HTTPException(status_code=400, detail=password_reset.INVALID_LINK)
    return {"success": True}


@app.post("/auth/student-registration", status_code=202)
def request_student_registration(body: StudentRegistrationRequest, connection: ConnectionDep):
    if not EMAIL_PATTERN.fullmatch(body.email):
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    if connection.execute(
        """
        SELECT 1 FROM app_users WHERE email = ?
        UNION ALL
        SELECT 1 FROM student_registration_requests
        WHERE email = ? OR participant_code = ?
        UNION ALL
        SELECT 1 FROM participants WHERE participant_code = ?
        LIMIT 1
        """,
        (body.email, body.email, body.participantCode, body.participantCode),
    ).fetchone():
        raise HTTPException(status_code=409, detail="That email or student ID is already registered or awaiting review.")
    try:
        with connection:
            connection.execute(
                """
                INSERT INTO student_registration_requests
                  (id, email, participant_code, name, password_hash)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    str(uuid4()),
                    body.email,
                    body.participantCode,
                    body.name,
                    create_password_hash(body.password),
                ),
            )
    except sqlite3.IntegrityError as error:
        raise HTTPException(
            status_code=409,
            detail="That email or student ID is already registered or awaiting review.",
        ) from error
    return {"success": True, "message": "Your request was sent to the teacher for approval."}


@app.post("/auth/student-signup", status_code=201)
def signup_student(body: StudentRegistrationRequest, connection: ConnectionDep):
    if not EMAIL_PATTERN.fullmatch(body.email):
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    student_id = str(uuid4())
    password_hash = create_password_hash(body.password)
    try:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute(
                "SELECT 1 FROM student_registration_requests WHERE email = ? OR participant_code = ?",
                (body.email, body.participantCode),
            ).fetchone():
                raise HTTPException(status_code=409, detail="This account already has a pending registration. Ask your teacher to review it.")
            connection.execute(
                "INSERT INTO app_users (id, email, password_hash, role) VALUES (?, ?, ?, 'student')",
                (student_id, body.email, password_hash),
            )
            connection.execute(
                "INSERT INTO participants (id, name, participant_code, app_user_id) VALUES (?, ?, ?, ?)",
                (str(uuid4()), body.name, body.participantCode, student_id),
            )
    except sqlite3.IntegrityError as error:
        raise HTTPException(status_code=409, detail="That email or student ID is already in use.") from error
    return {"success": True}


@app.get("/auth/me")
def me(user: UserDep):
    return {"id": user["id"], "email": user["email"], "role": user["role"]}


def student_participant(connection: sqlite3.Connection, user: sqlite3.Row) -> sqlite3.Row:
    if user["role"] != "student":
        raise HTTPException(status_code=403, detail="Student access is required.")
    participant = connection.execute(
        "SELECT id, name, participant_code, date(enrolled_at, '+330 minutes') AS joined_date FROM participants WHERE app_user_id = ?",
        (user["id"],),
    ).fetchone()
    if not participant:
        raise HTTPException(status_code=403, detail="This student account is not linked to an approved roster entry.")
    return participant


def local_profile_photo(connection: Connection, participant_id: str, key: bytes) -> str | None:
    photo = connection.execute(
        "SELECT ciphertext, nonce FROM profile_photos WHERE participant_id = ?", (participant_id,)
    ).fetchone()
    if not photo:
        return None
    image = AESGCM(key).decrypt(photo["nonce"], photo["ciphertext"], None)
    return "data:image/jpeg;base64," + base64.b64encode(image).decode("ascii")


def local_leave_requests(connection: Connection, participant_id: str | None = None) -> list[dict]:
    rows = connection.execute(
        """
        SELECT l.id, l.participant_id AS participantId, p.name AS participantName,
               p.participant_code AS participantCode, l.leave_type AS leaveType,
               l.start_date AS startDate, l.end_date AS endDate, l.note, l.status, l.created_at AS createdAt
        FROM student_leave_requests l JOIN participants p ON p.id = l.participant_id
        WHERE (? IS NULL OR l.participant_id = ?)
        ORDER BY (l.status = 'pending') DESC, l.created_at DESC
        """,
        (participant_id, participant_id),
    ).fetchall()
    return [dict(row) for row in rows]


@app.get("/student/workspace")
def student_workspace(request: Request, connection: ConnectionDep, user: UserDep):
    participant = student_participant(connection, user)
    records = connection.execute(
        """
        SELECT id, participant_id AS participantId, attendance_date AS date,
               checked_in_at AS timestamp, method, capture_ciphertext IS NOT NULL AS hasCapture
        FROM attendance_records
        WHERE participant_id = ?
        ORDER BY attendance_date DESC
        """,
        (participant["id"],),
    ).fetchall()
    has_template = connection.execute(
        "SELECT 1 FROM face_templates WHERE participant_id = ?",
        (participant["id"],),
    ).fetchone() is not None
    return {
        "participant": {
            "id": participant["id"],
            "name": participant["name"],
            "participantCode": participant["participant_code"],
            "faceEnrolled": has_template,
            "profilePhoto": local_profile_photo(connection, participant["id"], request.app.state.settings["encryption_key"]),
            "joinedDate": participant["joined_date"],
        },
        "records": [dict(row) for row in records],
        "leaveRequests": local_leave_requests(connection, participant["id"]),
        "calendar": training_calendar(connection),
    }


def store_profile_photo(connection: Connection, participant_id: str, body: StudentProfilePhotoRequest, key: bytes) -> None:
    if not body.consented or body.consentVersion != CONSENT_VERSION:
        raise HTTPException(status_code=400, detail="Separate profile photo consent is required.")
    try:
        image = decode_profile_photo(body.imageData)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(key).encrypt(nonce, image, None)
    connection.execute(
        """
        INSERT INTO profile_photos (participant_id, ciphertext, nonce) VALUES (?, ?, ?)
        ON CONFLICT (participant_id) DO UPDATE SET ciphertext = excluded.ciphertext, nonce = excluded.nonce
        """,
        (participant_id, ciphertext, nonce),
    )


@app.post("/student/profile-photo", status_code=201)
def save_student_profile_photo(
    body: StudentProfilePhotoRequest, request: Request, connection: ConnectionDep, user: UserDep
):
    participant = student_participant(connection, user)
    with connection:
        store_profile_photo(connection, participant["id"], body, request.app.state.settings["encryption_key"])
    return {"success": True}


@app.delete("/student/profile-photo")
def delete_student_profile_photo(connection: ConnectionDep, user: UserDep):
    participant = student_participant(connection, user)
    with connection:
        connection.execute("DELETE FROM profile_photos WHERE participant_id = ?", (participant["id"],))
    return {"success": True}


@app.post("/student/leave-requests", status_code=201)
def create_student_leave_request(body: StudentLeaveRequest, connection: ConnectionDep, user: UserDep):
    participant = student_participant(connection, user)
    if not body.note:
        raise HTTPException(status_code=422, detail="Enter a reason for your leave request.")
    if body.startDate < datetime.now(TIME_ZONE).date():
        raise HTTPException(status_code=422, detail="Leave requests must start today or on a future date.")
    start, end = body.startDate.isoformat(), body.endDate.isoformat()
    leave_id = str(uuid4())
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute(
            """
            SELECT 1 FROM student_leave_requests WHERE participant_id = ?
            AND status IN ('pending', 'approved') AND start_date <= ? AND end_date >= ?
            """,
            (participant["id"], end, start),
        ).fetchone():
            raise HTTPException(status_code=409, detail="You already have a pending or approved leave request for those dates.")
        connection.execute(
            """
            INSERT INTO student_leave_requests (id, participant_id, leave_type, start_date, end_date, note)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (leave_id, participant["id"], body.leaveType, start, end, body.note),
        )
    return {"success": True, "id": leave_id}


@app.post("/student/face-template", status_code=201)
def enroll_student_face(
    body: StudentFaceEnrollmentRequest,
    request: Request,
    connection: ConnectionDep,
    user: UserDep,
):
    participant = student_participant(connection, user)
    if body.consented is not True or body.consentVersion != CONSENT_VERSION:
        raise HTTPException(status_code=400, detail="Current participant consent is required.")
    descriptor = valid_descriptor_or_400(body.descriptor)
    ciphertext, nonce = encrypt_descriptor(descriptor, request.app.state.settings["encryption_key"])
    with connection:
        connection.execute(
            """
            INSERT INTO face_templates (participant_id, ciphertext, nonce)
            VALUES (?, ?, ?)
            ON CONFLICT (participant_id) DO UPDATE
              SET ciphertext = excluded.ciphertext,
                  nonce = excluded.nonce,
                  created_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            """,
            (participant["id"], ciphertext, nonce),
        )
        connection.execute(
            """
            UPDATE participants
            SET consented_at = ?, consented_by = ?, consent_version = ?
            WHERE id = ?
            """,
            (datetime.now(timezone.utc).isoformat(), user["id"], CONSENT_VERSION, participant["id"]),
        )
        if body.profilePhoto is not None:
            store_profile_photo(connection, participant["id"], body.profilePhoto, request.app.state.settings["encryption_key"])
    return {"success": True}


@app.delete("/student/face-template")
def delete_student_face(connection: ConnectionDep, user: UserDep):
    participant = student_participant(connection, user)
    with connection:
        connection.execute("DELETE FROM face_templates WHERE participant_id = ?", (participant["id"],))
        connection.execute(
            """
            UPDATE participants
            SET consented_at = NULL, consented_by = NULL, consent_version = NULL
            WHERE id = ?
            """,
            (participant["id"],),
        )
    return {"success": True}


@app.post("/student/check-in", status_code=201)
def student_face_checkin(
    body: StudentCheckInRequest,
    request: Request,
    connection: ConnectionDep,
    user: UserDep,
):
    participant = student_participant(connection, user)
    attendance_date = ensure_attendance_window()
    override = connection.execute("SELECT kind FROM training_calendar WHERE day = ?", (attendance_date,)).fetchone()
    require_training_day(attendance_date, override["kind"] if override else None)
    require_training_location(body.location)
    if connection.execute(
        """
        SELECT 1 FROM student_leave_requests
        WHERE participant_id = ? AND status = 'approved' AND ? BETWEEN start_date AND end_date
        """,
        (participant["id"], attendance_date),
    ).fetchone():
        raise HTTPException(status_code=409, detail="You have approved leave today.")
    descriptor = valid_descriptor_or_400(body.descriptor)
    template = connection.execute(
        "SELECT ciphertext, nonce FROM face_templates WHERE participant_id = ?",
        (participant["id"],),
    ).fetchone()
    if not template:
        raise HTTPException(status_code=409, detail="Set up optional face matching or ask your teacher for assisted check-in.")
    try:
        stored_descriptor = decrypt_descriptor(
            template["ciphertext"],
            template["nonce"],
            request.app.state.settings["encryption_key"],
        )
    except (ValueError, TypeError, InvalidTag) as error:
        logger.exception("Local demo student face template could not be decrypted.")
        raise HTTPException(status_code=500, detail="Face matching is temporarily unavailable.") from error
    if euclidean_distance(descriptor, stored_descriptor) > MATCH_THRESHOLD:
        raise HTTPException(status_code=404, detail="Your face did not match this account. Ask your teacher for help.")

    capture = encrypt_capture(body.capturePhoto, request.app.state.settings["encryption_key"])

    try:
        with connection:
            connection.execute(
                """
                INSERT INTO attendance_records
                  (id, participant_id, attendance_date, checked_in_at, method, recorded_by, capture_ciphertext, capture_nonce)
                VALUES (?, ?, ?, ?, 'face', ?, ?, ?)
                """,
                (
                    str(uuid4()),
                    participant["id"],
                    attendance_date,
                    datetime.now(timezone.utc).isoformat(),
                    user["id"],
                    *capture,
                ),
            )
    except sqlite3.IntegrityError as error:
        if "attendance_records.participant_id" in str(error).lower():
            raise HTTPException(status_code=409, detail="You already checked in today.") from error
        raise
    return {"success": True}


@app.get("/attendance/records/{record_id}/capture")
def read_attendance_capture(record_id: UUID, request: Request, connection: ConnectionDep, user: UserDep):
    if user["role"] not in ("admin", "student"):
        raise HTTPException(status_code=403, detail="You cannot view attendance captures.")
    row = connection.execute(
        """
        SELECT a.capture_ciphertext, a.capture_nonce
        FROM attendance_records a JOIN participants p ON p.id = a.participant_id
        WHERE a.id = ? AND (? OR p.app_user_id = ?)
        """,
        (str(record_id), user["role"] == "admin", user["id"]),
    ).fetchone()
    return JSONResponse(
        capture_data(row, request.app.state.settings["encryption_key"]),
        headers={"Cache-Control": "no-store"},
    )


@app.post("/attendance/actions", status_code=201)
def attendance_action(body: AttendanceAction, request: Request, connection: ConnectionDep, user: UserDep):
    action = body.action
    if user["role"] == "student":
        raise HTTPException(status_code=403, detail="Use the student attendance portal for your check-in.")
    if action in ("enroll", "delete-all") and user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Administrator access is required.")

    if action == "enroll":
        name = (body.name or "").strip()
        participant_code = (body.participantCode or "").strip()
        if not name or len(name) > 80 or not participant_code or len(participant_code) > 40:
            raise HTTPException(status_code=400, detail="Enter a valid participant name and ID.")
        if body.consented is not True or body.consentVersion != CONSENT_VERSION:
            raise HTTPException(status_code=400, detail="Current participant consent is required.")
        descriptor = valid_descriptor_or_400(body.descriptor)
        ciphertext, nonce = encrypt_descriptor(descriptor, request.app.state.settings["encryption_key"])
        participant_id = str(uuid4())
        try:
            with connection:
                connection.execute(
                    """
                    INSERT INTO participants
                      (id, name, participant_code, consented_at, consented_by, consent_version)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        participant_id,
                        name,
                        participant_code,
                        datetime.now(timezone.utc).isoformat(),
                        user["id"],
                        CONSENT_VERSION,
                    ),
                )
                connection.execute(
                    "INSERT INTO face_templates (participant_id, ciphertext, nonce) VALUES (?, ?, ?)",
                    (participant_id, ciphertext, nonce),
                )
        except sqlite3.IntegrityError as error:
            if "participant_code" in str(error).lower():
                raise HTTPException(status_code=409, detail="That participant ID is already in use.") from error
            raise
        return {"success": True}

    if action == "delete-all":
        with connection:
            connection.execute(
                """
                UPDATE app_users
                SET is_active = 0
                WHERE id IN (SELECT app_user_id FROM participants WHERE app_user_id IS NOT NULL)
                """
            )
            connection.execute("DELETE FROM participants")
            connection.execute("DELETE FROM student_registration_requests")
        return {"success": True}

    if action in ("face-checkin", "manual-checkin"):
        if action == "manual-checkin" and user["role"] != "admin":
            raise HTTPException(
                status_code=403,
                detail="Administrator access is required for staff-assisted check-in.",
            )
        attendance_date = ensure_attendance_window()
        participant_id: str | None = None
        if action == "manual-checkin":
            try:
                participant_id = str(UUID(body.participantId or ""))
            except ValueError as error:
                raise HTTPException(status_code=400, detail="Choose a participant.") from error
            if not connection.execute(
                "SELECT 1 FROM participants WHERE id = ?", (participant_id,)
            ).fetchone():
                raise HTTPException(status_code=404, detail="That participant no longer exists.")
        else:
            descriptor = valid_descriptor_or_400(body.descriptor)
            templates = connection.execute(
                "SELECT participant_id, ciphertext, nonce FROM face_templates ORDER BY participant_id"
            ).fetchall()
            best_distance = float("inf")
            try:
                for template in templates:
                    stored_descriptor = decrypt_descriptor(
                        template["ciphertext"],
                        template["nonce"],
                        request.app.state.settings["encryption_key"],
                    )
                    candidate_distance = euclidean_distance(descriptor, stored_descriptor)
                    if candidate_distance < best_distance:
                        best_distance = candidate_distance
                        participant_id = template["participant_id"]
            except (ValueError, TypeError, InvalidTag) as error:
                logger.exception("Local demo face template could not be decrypted.")
                raise HTTPException(status_code=500, detail="Face matching is temporarily unavailable.") from error
            if participant_id is None or best_distance > MATCH_THRESHOLD:
                raise HTTPException(
                    status_code=404,
                    detail="No matching participant found. Ask staff to confirm and use manual check-in.",
                )

        capture = (None, None)
        if action == "face-checkin":
            capture = encrypt_capture(body.capturePhoto, request.app.state.settings["encryption_key"])
        try:
            with connection:
                connection.execute(
                    """
                    INSERT INTO attendance_records
                      (id, participant_id, attendance_date, checked_in_at, method, recorded_by, capture_ciphertext, capture_nonce)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid4()),
                        participant_id,
                        attendance_date,
                        datetime.now(timezone.utc).isoformat(),
                        "face" if action == "face-checkin" else "manual",
                        user["id"],
                        *capture,
                    ),
                )
        except sqlite3.IntegrityError as error:
            if "attendance_records.participant_id" in str(error).lower():
                raise HTTPException(status_code=409, detail="This participant already checked in today.") from error
            raise
        return {"success": True}

    raise HTTPException(status_code=400, detail="Unknown attendance action.")


def training_calendar(connection: Connection):
    return [dict(row) for row in connection.execute("SELECT day, kind, label FROM training_calendar ORDER BY day")]


@app.post("/admin/training-calendar")
def save_training_day(body: TrainingCalendarRequest, connection: ConnectionDep, user: AdminDep):
    with connection:
        connection.execute(
            """
            INSERT INTO training_calendar (day, kind, label) VALUES (?, ?, ?)
            ON CONFLICT (day) DO UPDATE SET kind = excluded.kind, label = excluded.label
            """,
            (body.day.isoformat(), body.kind, body.label),
        )
    return {"success": True}


@app.delete("/admin/training-calendar/{day}")
def delete_training_day(day: date, connection: ConnectionDep, user: AdminDep):
    with connection:
        connection.execute("DELETE FROM training_calendar WHERE day = ?", (day.isoformat(),))
    return {"success": True}


@app.get("/admin/workspace")
def admin_workspace(request: Request, connection: ConnectionDep, user: AdminDep):
    participants = connection.execute(
        """
        SELECT id, name, participant_code AS participantCode,
               consented_at AS consentedAt, enrolled_at AS enrolledAt,
               (SELECT email FROM app_users WHERE id = participants.app_user_id AND is_active) AS email,
               EXISTS (SELECT 1 FROM face_templates ft WHERE ft.participant_id = participants.id)
                 AS faceEnrolled
        FROM participants ORDER BY name
        """
    ).fetchall()
    records = connection.execute(
        """
        SELECT id, participant_id AS participantId, attendance_date AS date,
               checked_in_at AS timestamp, method, capture_ciphertext IS NOT NULL AS hasCapture
        FROM attendance_records ORDER BY checked_in_at DESC
        """
    ).fetchall()
    requests = connection.execute(
        """
        SELECT id, email, participant_code AS participantCode, name, created_at AS createdAt
        FROM student_registration_requests
        ORDER BY created_at
        """
    ).fetchall()
    return {
        "participants": [
            dict(row, profilePhoto=local_profile_photo(connection, row["id"], request.app.state.settings["encryption_key"]))
            for row in participants
        ],
        "records": [dict(row) for row in records],
        "studentRegistrationRequests": [dict(row) for row in requests],
        "leaveRequests": local_leave_requests(connection),
        "calendar": training_calendar(connection),
    }


@app.post("/admin/leave-requests/{request_id}/review")
def review_student_leave_request(request_id: UUID, body: LeaveReviewRequest, connection: ConnectionDep, user: AdminDep):
    with connection:
        updated = connection.execute(
            "UPDATE student_leave_requests SET status = ? WHERE id = ? AND status = 'pending'",
            (body.status, str(request_id)),
        )
        if not updated.rowcount:
            if not connection.execute("SELECT 1 FROM student_leave_requests WHERE id = ?", (str(request_id),)).fetchone():
                raise HTTPException(status_code=404, detail="Leave request not found.")
            raise HTTPException(status_code=409, detail="This leave request has already been reviewed.")
    return {"success": True}


@app.post("/admin/registration-requests/{request_id}/approve", status_code=201)
def approve_student_registration(request_id: UUID, connection: ConnectionDep, user: AdminDep):
    request_row = connection.execute(
        """
        SELECT id, email, participant_code, name, password_hash
        FROM student_registration_requests
        WHERE id = ?
        """,
        (str(request_id),),
    ).fetchone()
    if not request_row:
        raise HTTPException(status_code=404, detail="Registration request not found.")
    if connection.execute(
        "SELECT 1 FROM participants WHERE participant_code = ?",
        (request_row["participant_code"],),
    ).fetchone():
        raise HTTPException(status_code=409, detail="That student ID is already in the roster.")

    student_id = str(uuid4())
    participant_id = str(uuid4())
    try:
        with connection:
            connection.execute(
                """
                INSERT INTO app_users (id, email, password_hash, role)
                VALUES (?, ?, ?, 'student')
                """,
                (student_id, request_row["email"], request_row["password_hash"]),
            )
            connection.execute(
                """
                INSERT INTO participants (id, participant_code, name, app_user_id)
                VALUES (?, ?, ?, ?)
                """,
                (participant_id, request_row["participant_code"], request_row["name"], student_id),
            )
            connection.execute(
                "DELETE FROM student_registration_requests WHERE id = ?",
                (str(request_id),),
            )
    except sqlite3.IntegrityError as error:
        raise HTTPException(status_code=409, detail="The email or student ID is already in use.") from error
    return {"success": True}


@app.delete("/admin/registration-requests/{request_id}")
def reject_student_registration(request_id: UUID, connection: ConnectionDep, user: AdminDep):
    with connection:
        result = connection.execute(
            "DELETE FROM student_registration_requests WHERE id = ?",
            (str(request_id),),
        )
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Registration request not found.")
    return {"success": True}


@app.delete("/admin/participants/{participant_id}")
def delete_participant(participant_id: UUID, connection: ConnectionDep, user: AdminDep):
    with connection:
        participant = connection.execute(
            "SELECT app_user_id FROM participants WHERE id = ?",
            (str(participant_id),),
        ).fetchone()
        if not participant:
            raise HTTPException(status_code=404, detail="Participant not found.")
        if participant["app_user_id"]:
            connection.execute(
                "UPDATE app_users SET is_active = 0 WHERE id = ?",
                (participant["app_user_id"],),
            )
        connection.execute("DELETE FROM participants WHERE id = ?", (str(participant_id),))
    return {"success": True}


@app.delete("/admin/attendance/{record_id}")
def delete_attendance_record(record_id: UUID, connection: ConnectionDep, user: AdminDep):
    with connection:
        result = connection.execute("DELETE FROM attendance_records WHERE id = ?", (str(record_id),))
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Attendance record not found.")
    return {"success": True}
