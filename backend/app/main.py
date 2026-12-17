import base64
import logging
import os
import re
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

import jwt
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from psycopg import Connection
from psycopg.conninfo import conninfo_to_dict
from psycopg.errors import ForeignKeyViolation, UndefinedColumn, UndefinedTable, UniqueViolation
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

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
    create_password_hash,
    decode_profile_photo,
    decrypt_descriptor,
    encrypt_descriptor,
    euclidean_distance,
    issue_access_token,
    is_attendance_time_open,
    read_access_token,
    validate_descriptor,
    verify_password,
)

logger = logging.getLogger("aarohan.api")
bearer = HTTPBearer(auto_error=False)
EMAIL_PATTERN = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}$")
CONSENT_VERSION = "aarohan-face-consent-v1"
MATCH_THRESHOLD = 0.48


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.security import required_settings

    settings = required_settings()
    connection_options: dict[str, Any] = {"row_factory": dict_row}
    database_host = conninfo_to_dict(settings["database_url"]).get("host", "")
    if database_host.lower() not in {"localhost", "127.0.0.1", "::1"}:
        connection_options["sslmode"] = "require"
    pool = ConnectionPool(
        conninfo=settings["database_url"],
        min_size=1,
        max_size=10,
        kwargs=connection_options,
        open=False,
    )
    pool.open(wait=True)
    app.state.settings = settings
    app.state.pool = pool
    try:
        yield
    finally:
        pool.close()


app = FastAPI(title="Aarohan Attendance API", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


@app.middleware("http")
async def configured_cors(request: Request, call_next):
    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > 65_536:
        return JSONResponse(status_code=413, content={"detail": "Request is too large."})
    origin = request.headers.get("origin")
    if origin:
        origin = origin.rstrip("/")
        if origin not in request.app.state.settings["app_origins"]:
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


def get_connection(request: Request):
    with request.app.state.pool.connection() as connection:
        yield connection


ConnectionDep = Annotated[Connection, Depends(get_connection)]


def current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    connection: ConnectionDep,
) -> dict[str, Any]:
    if not credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sign in is required.")
    try:
        user_id = read_access_token(credentials.credentials, request.app.state.settings["jwt_secret"])
    except (jwt.InvalidTokenError, ValueError, KeyError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Your session is invalid or expired.")
    user = connection.execute(
        "SELECT id, email, role FROM public.app_users WHERE id = %s AND is_active = TRUE",
        (user_id,),
    ).fetchone()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="This account is inactive.")
    return user


UserDep = Annotated[dict[str, Any], Depends(current_user)]


def require_admin(user: UserDep) -> dict[str, Any]:
    if user["role"] != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator access is required.")
    return user


AdminDep = Annotated[dict[str, Any], Depends(require_admin)]


def database_ist_now(connection: Connection):
    return connection.execute("SELECT timezone('Asia/Kolkata', clock_timestamp()) AS ist_now").fetchone()["ist_now"]


def ensure_attendance_window(connection: Connection):
    local_now = database_ist_now(connection)
    if not is_attendance_time_open(local_now):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Check-in is available only from 1:30 PM through 4:00 PM Asia/Kolkata.",
        )
    return local_now.date()


def valid_descriptor_or_400(value: list[float] | None) -> list[float]:
    try:
        return validate_descriptor(value)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


def encrypted_profile_photo(connection: Connection, participant_id: UUID, key: bytes) -> str | None:
    photo = connection.execute(
        "SELECT ciphertext, nonce FROM public.profile_photos WHERE participant_id = %s",
        (participant_id,),
    ).fetchone()
    if not photo:
        return None
    try:
        image = AESGCM(key).decrypt(photo["nonce"], photo["ciphertext"], None)
    except InvalidTag as error:
        logger.exception("A stored student profile photo could not be decrypted.")
        raise HTTPException(status_code=500, detail="A student profile photo could not be loaded.") from error
    return "data:image/jpeg;base64," + base64.b64encode(image).decode("ascii")


@app.get("/health")
def health(connection: ConnectionDep):
    try:
        connection.execute("SELECT capture_ciphertext, capture_nonce FROM public.attendance_records LIMIT 0")
    except (UndefinedColumn, UndefinedTable) as error:
        raise HTTPException(status_code=503, detail="The attendance database migrations are incomplete.") from error
    return {"status": "ok"}


@app.post("/auth/login")
def login(body: LoginRequest, request: Request, connection: ConnectionDep):
    email = body.email
    if not EMAIL_PATTERN.fullmatch(email):
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    user = connection.execute(
        "SELECT id, email, role, password_hash, is_active FROM public.app_users WHERE email = %s",
        (email,),
    ).fetchone()
    password_ok = verify_password(body.password, user["password_hash"] if user else None)
    if not user or not user["is_active"] or not password_ok:
        raise HTTPException(status_code=401, detail="Sign-in failed. Check your credentials or ask your administrator.")
    token = issue_access_token(user["id"], request.app.state.settings["jwt_secret"])
    return {
        "accessToken": token,
        "user": {"id": str(user["id"]), "email": user["email"], "role": user["role"]},
    }


@app.post("/auth/password-reset", status_code=202)
def request_password_reset(body: EmailRequest, request: Request, background: BackgroundTasks, connection: ConnectionDep):
    origin = password_reset.reset_origin()
    user = connection.execute(
        "SELECT id, email, password_hash FROM public.app_users WHERE email = %s AND is_active",
        (body.email,),
    ).fetchone()
    if user:
        token = password_reset.issue_reset_token(user["id"], user["password_hash"], request.app.state.settings["jwt_secret"])
        background.add_task(password_reset.send_reset_mail, user["email"], token, origin)
    return {"message": password_reset.RESET_MESSAGE}


@app.post("/auth/password-reset/complete")
def complete_password_reset(body: NewPasswordRequest, request: Request, connection: ConnectionDep):
    user_id = password_reset.reset_subject(body.token)
    user = connection.execute(
        "SELECT password_hash FROM public.app_users WHERE id = %s AND is_active", (user_id,)
    ).fetchone()
    if not user:
        raise HTTPException(status_code=400, detail=password_reset.INVALID_LINK)
    old_hash = user["password_hash"]
    password_reset.verify_reset_token(body.token, old_hash, request.app.state.settings["jwt_secret"])
    updated = connection.execute(
        "UPDATE public.app_users SET password_hash = %s WHERE id = %s AND password_hash = %s AND is_active",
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
        SELECT 1
        FROM public.app_users
        WHERE email = %s
        UNION ALL
        SELECT 1
        FROM public.student_registration_requests
        WHERE email = %s OR lower(participant_code) = lower(%s)
        UNION ALL
        SELECT 1
        FROM public.participants
        WHERE lower(participant_code) = lower(%s)
        LIMIT 1
        """,
        (body.email, body.email, body.participantCode, body.participantCode),
    ).fetchone():
        raise HTTPException(status_code=409, detail="That email or student ID is already registered or awaiting review.")
    try:
        connection.execute(
            """
            INSERT INTO public.student_registration_requests
              (email, participant_code, name, password_hash)
            VALUES (%s, %s, %s, %s)
            """,
            (
                body.email,
                body.participantCode,
                body.name,
                create_password_hash(body.password),
            ),
        )
    except UniqueViolation as error:
        raise HTTPException(
            status_code=409,
            detail="That email or student ID is already registered or awaiting review.",
        ) from error
    return {"success": True, "message": "Your request was sent to the teacher for approval."}


@app.post("/auth/student-signup", status_code=201)
def signup_student(body: StudentRegistrationRequest, connection: ConnectionDep):
    if not EMAIL_PATTERN.fullmatch(body.email):
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    if connection.execute(
        "SELECT 1 FROM public.student_registration_requests WHERE email = %s OR lower(participant_code) = lower(%s)",
        (body.email, body.participantCode),
    ).fetchone():
        raise HTTPException(status_code=409, detail="This account already has a pending registration. Ask your teacher to review it.")
    try:
        with connection.transaction():
            student = connection.execute(
                "INSERT INTO public.app_users (email, password_hash, role) VALUES (%s, %s, 'student') RETURNING id",
                (body.email, create_password_hash(body.password)),
            ).fetchone()
            connection.execute(
                "INSERT INTO public.participants (name, participant_code, app_user_id) VALUES (%s, %s, %s)",
                (body.name, body.participantCode, student["id"]),
            )
    except UniqueViolation as error:
        raise HTTPException(status_code=409, detail="That email or student ID is already in use.") from error
    return {"success": True}


@app.get("/auth/me")
def me(user: UserDep):
    return {"id": str(user["id"]), "email": user["email"], "role": user["role"]}


@app.get("/auth/setup-status")
def setup_status():
    return {"setupRequired": False}


def student_participant(connection: Connection, user: dict[str, Any]):
    if user["role"] != "student":
        raise HTTPException(status_code=403, detail="Student access is required.")
    participant = connection.execute(
        "SELECT id, name, participant_code, timezone('Asia/Kolkata', enrolled_at)::date::text AS joined_date FROM public.participants WHERE app_user_id = %s",
        (user["id"],),
    ).fetchone()
    if not participant:
        raise HTTPException(status_code=403, detail="This student account is not linked to an approved roster entry.")
    return participant


@app.get("/student/workspace")
def student_workspace(request: Request, connection: ConnectionDep, user: UserDep):
    participant = student_participant(connection, user)
    records = connection.execute(
        """
        SELECT id::text AS id, participant_id::text AS "participantId",
               attendance_date::text AS date, checked_in_at AS timestamp, method,
               capture_ciphertext IS NOT NULL AS "hasCapture"
        FROM public.attendance_records
        WHERE participant_id = %s
        ORDER BY attendance_date DESC
        """,
        (participant["id"],),
    ).fetchall()
    has_template = connection.execute(
        "SELECT 1 FROM public.face_templates WHERE participant_id = %s",
        (participant["id"],),
    ).fetchone() is not None
    face_photo = encrypted_profile_photo(
        connection,
        participant["id"],
        request.app.state.settings["encryption_key"],
    )
    leave_requests = connection.execute(
        """
        SELECT id::text AS id, leave_type AS "leaveType", start_date::text AS "startDate",
               end_date::text AS "endDate", note, status, created_at AS "createdAt"
        FROM public.student_leave_requests
        WHERE participant_id = %s
        ORDER BY created_at DESC
        """,
        (participant["id"],),
    ).fetchall()
    return {
        "participant": {
            "id": str(participant["id"]),
            "name": participant["name"],
            "participantCode": participant["participant_code"],
            "faceEnrolled": has_template,
            "profilePhoto": face_photo,
            "joinedDate": participant["joined_date"],
        },
        "records": records,
        "leaveRequests": leave_requests,
        "calendar": training_calendar(connection),
    }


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
    with connection.transaction():
        connection.execute(
            """
            INSERT INTO public.face_templates (participant_id, ciphertext, nonce)
            VALUES (%s, %s, %s)
            ON CONFLICT (participant_id) DO UPDATE
              SET ciphertext = EXCLUDED.ciphertext,
                  nonce = EXCLUDED.nonce,
                  created_at = now()
            """,
            (participant["id"], ciphertext, nonce),
        )
        connection.execute(
            """
            UPDATE public.participants
            SET consented_at = now(), consented_by = %s, consent_version = %s
            WHERE id = %s
            """,
            (user["id"], CONSENT_VERSION, participant["id"]),
        )
        if body.profilePhoto is not None:
            store_profile_photo(connection, participant["id"], body.profilePhoto, request.app.state.settings["encryption_key"])
    return {"success": True}


@app.delete("/student/face-template")
def delete_student_face(connection: ConnectionDep, user: UserDep):
    participant = student_participant(connection, user)
    with connection.transaction():
        connection.execute(
            "DELETE FROM public.face_templates WHERE participant_id = %s",
            (participant["id"],),
        )
        connection.execute(
            """
            UPDATE public.participants
            SET consented_at = NULL, consented_by = NULL, consent_version = NULL
            WHERE id = %s
            """,
            (participant["id"],),
        )
    return {"success": True}


def store_profile_photo(connection: Connection, participant_id: UUID, body: StudentProfilePhotoRequest, key: bytes) -> None:
    if body.consented is not True or body.consentVersion != CONSENT_VERSION:
        raise HTTPException(status_code=400, detail="Separate profile photo consent is required.")
    try:
        image = decode_profile_photo(body.imageData)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, image, None)
    connection.execute(
        """
        INSERT INTO public.profile_photos (participant_id, ciphertext, nonce)
        VALUES (%s, %s, %s)
        ON CONFLICT (participant_id) DO UPDATE
          SET ciphertext = EXCLUDED.ciphertext,
              nonce = EXCLUDED.nonce,
              created_at = now()
        """,
        (participant_id, ciphertext, nonce),
    )


@app.post("/student/profile-photo", status_code=201)
def save_student_profile_photo(
    body: StudentProfilePhotoRequest,
    request: Request,
    connection: ConnectionDep,
    user: UserDep,
):
    participant = student_participant(connection, user)
    with connection.transaction():
        store_profile_photo(connection, participant["id"], body, request.app.state.settings["encryption_key"])
    return {"success": True}


@app.delete("/student/profile-photo")
def delete_student_profile_photo(connection: ConnectionDep, user: UserDep):
    participant = student_participant(connection, user)
    connection.execute(
        "DELETE FROM public.profile_photos WHERE participant_id = %s",
        (participant["id"],),
    )
    return {"success": True}


@app.get("/admin/participants/{participant_id}/profile-photo")
def read_student_profile_photo(
    participant_id: UUID,
    request: Request,
    connection: ConnectionDep,
    user: AdminDep,
):
    if not connection.execute(
        "SELECT 1 FROM public.participants WHERE id = %s",
        (participant_id,),
    ).fetchone():
        raise HTTPException(status_code=404, detail="Student profile not found.")
    image = encrypted_profile_photo(
        connection,
        participant_id,
        request.app.state.settings["encryption_key"],
    )
    if not image:
        raise HTTPException(status_code=404, detail="No profile photo is available.")
    return {"imageData": image}


@app.post("/student/check-in", status_code=201)
def student_face_checkin(
    body: StudentCheckInRequest,
    request: Request,
    connection: ConnectionDep,
    user: UserDep,
):
    participant = student_participant(connection, user)
    attendance_date = ensure_attendance_window(connection)
    override = connection.execute("SELECT kind FROM public.training_calendar WHERE day = %s", (attendance_date,)).fetchone()
    require_training_day(attendance_date.isoformat(), override["kind"] if override else None)
    require_training_location(body.location)
    if connection.execute(
        """
        SELECT 1 FROM public.student_leave_requests
        WHERE participant_id = %s AND status = 'approved' AND %s BETWEEN start_date AND end_date
        """,
        (participant["id"], attendance_date),
    ).fetchone():
        raise HTTPException(status_code=409, detail="You have approved leave today.")
    descriptor = valid_descriptor_or_400(body.descriptor)
    template = connection.execute(
        """
        SELECT ciphertext, nonce
        FROM public.face_templates
        WHERE participant_id = %s
        """,
        (participant["id"],),
    ).fetchone()
    if not template:
        raise HTTPException(status_code=409, detail="Register your face before checking in.")
    try:
        stored_descriptor = decrypt_descriptor(
            template["ciphertext"],
            template["nonce"],
            request.app.state.settings["encryption_key"],
        )
    except (ValueError, TypeError, InvalidTag) as error:
        logger.exception("Student face template could not be decoded.")
        raise HTTPException(status_code=500, detail="Face matching is temporarily unavailable.") from error
    if euclidean_distance(descriptor, stored_descriptor) > MATCH_THRESHOLD:
        raise HTTPException(status_code=404, detail="Your face did not match this account. Ask your teacher for help.")
    capture = encrypt_capture(body.capturePhoto, request.app.state.settings["encryption_key"])

    try:
        connection.execute(
            """
            INSERT INTO public.attendance_records
              (participant_id, attendance_date, method, recorded_by, capture_ciphertext, capture_nonce)
            VALUES (%s, %s, 'face', %s, %s, %s)
            """,
            (participant["id"], attendance_date, user["id"], *capture),
        )
    except UniqueViolation as error:
        raise HTTPException(status_code=409, detail="You already checked in today.") from error
    return {"success": True}


@app.post("/student/leave-requests", status_code=201)
def create_student_leave_request(
    body: StudentLeaveRequest,
    connection: ConnectionDep,
    user: UserDep,
):
    participant = student_participant(connection, user)
    if not body.note:
        raise HTTPException(status_code=422, detail="Enter a reason for your leave request.")
    today = database_ist_now(connection).date()
    if body.startDate < today:
        raise HTTPException(status_code=422, detail="Leave requests must start today or on a future date.")
    connection.execute(
        "SELECT id FROM public.participants WHERE id = %s FOR NO KEY UPDATE",
        (participant["id"],),
    )
    overlap = connection.execute(
        """
        SELECT 1
        FROM public.student_leave_requests
        WHERE participant_id = %s
          AND status IN ('pending', 'approved')
          AND start_date <= %s
          AND end_date >= %s
        LIMIT 1
        """,
        (participant["id"], body.endDate, body.startDate),
    ).fetchone()
    if overlap:
        raise HTTPException(status_code=409, detail="You already have a pending or approved leave request for those dates.")
    leave = connection.execute(
        """
        INSERT INTO public.student_leave_requests
          (participant_id, leave_type, start_date, end_date, note)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING id
        """,
        (participant["id"], body.leaveType, body.startDate, body.endDate, body.note),
    ).fetchone()
    return {"success": True, "id": str(leave["id"])}


@app.get("/attendance/records/{record_id}/capture")
def read_attendance_capture(record_id: UUID, request: Request, connection: ConnectionDep, user: UserDep):
    if user["role"] not in ("admin", "student"):
        raise HTTPException(status_code=403, detail="You cannot view attendance captures.")
    row = connection.execute(
        """
        SELECT a.capture_ciphertext, a.capture_nonce
        FROM public.attendance_records a JOIN public.participants p ON p.id = a.participant_id
        WHERE a.id = %s AND (%s OR p.app_user_id = %s)
        """,
        (record_id, user["role"] == "admin", user["id"]),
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
        if not name or not participant_code:
            raise HTTPException(status_code=400, detail="Enter a valid participant name and ID.")
        if body.consented is not True or body.consentVersion != CONSENT_VERSION:
            raise HTTPException(status_code=400, detail="Current participant consent is required.")
        descriptor = valid_descriptor_or_400(body.descriptor)
        ciphertext, nonce = encrypt_descriptor(descriptor, request.app.state.settings["encryption_key"])
        try:
            with connection.transaction():
                participant = connection.execute(
                    """
                    INSERT INTO public.participants
                      (name, participant_code, consented_at, consented_by, consent_version)
                    VALUES (%s, %s, now(), %s, %s)
                    RETURNING id
                    """,
                    (name, participant_code, user["id"], CONSENT_VERSION),
                ).fetchone()
                connection.execute(
                    "INSERT INTO public.face_templates (participant_id, ciphertext, nonce) VALUES (%s, %s, %s)",
                    (participant["id"], ciphertext, nonce),
                )
        except UniqueViolation as error:
            raise HTTPException(status_code=409, detail="That participant ID is already in use.") from error
        return {"success": True}

    if action == "delete-all":
        with connection.transaction():
            connection.execute(
                """
                UPDATE public.app_users
                SET is_active = FALSE
                WHERE id IN (SELECT app_user_id FROM public.participants WHERE app_user_id IS NOT NULL)
                """
            )
            connection.execute("DELETE FROM public.participants")
            connection.execute("DELETE FROM public.student_registration_requests")
        return {"success": True}

    if action in ("face-checkin", "manual-checkin"):
        if action == "manual-checkin" and user["role"] != "admin":
            raise HTTPException(status_code=403, detail="Administrator access is required for staff-assisted check-in.")
        attendance_date = ensure_attendance_window(connection)
        participant_id: UUID | None = None
        if action == "manual-checkin":
            try:
                participant_id = UUID(body.participantId or "")
            except ValueError as error:
                raise HTTPException(status_code=400, detail="Choose a participant.") from error
            if not connection.execute(
                "SELECT 1 FROM public.participants WHERE id = %s", (participant_id,)
            ).fetchone():
                raise HTTPException(status_code=404, detail="That participant no longer exists.")
        else:
            descriptor = valid_descriptor_or_400(body.descriptor)
            templates = connection.execute(
                """
                SELECT participant_id, ciphertext, nonce
                FROM public.face_templates
                ORDER BY participant_id
                """
            ).fetchall()
            best_distance = float("inf")
            encryption_key = request.app.state.settings["encryption_key"]
            try:
                for template in templates:
                    stored_descriptor = decrypt_descriptor(
                        template["ciphertext"], template["nonce"], encryption_key
                    )
                    candidate_distance = euclidean_distance(descriptor, stored_descriptor)
                    if candidate_distance < best_distance:
                        best_distance = candidate_distance
                        participant_id = template["participant_id"]
            except (ValueError, TypeError, InvalidTag) as error:
                logger.exception("Stored face template could not be decoded.")
                raise HTTPException(status_code=500, detail="A stored face template could not be checked.") from error
            if participant_id is None or best_distance > MATCH_THRESHOLD:
                raise HTTPException(
                    status_code=404,
                    detail="No matching participant found. Try scanning again in good lighting.",
                )

        capture = (None, None)
        if action == "face-checkin":
            capture = encrypt_capture(body.capturePhoto, request.app.state.settings["encryption_key"])
        try:
            connection.execute(
                """
                INSERT INTO public.attendance_records
                  (participant_id, attendance_date, method, recorded_by, capture_ciphertext, capture_nonce)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (participant_id, attendance_date, "face" if action == "face-checkin" else "manual", user["id"], *capture),
            )
        except UniqueViolation as error:
            raise HTTPException(status_code=409, detail="This participant already checked in today.") from error
        except ForeignKeyViolation as error:
            raise HTTPException(status_code=404, detail="That participant no longer exists.") from error
        return {"success": True}

    raise HTTPException(status_code=400, detail="Unknown attendance action.")


def training_calendar(connection: Connection):
    return connection.execute("SELECT day::text AS day, kind, label FROM public.training_calendar ORDER BY day").fetchall()


@app.post("/admin/training-calendar")
def save_training_day(body: TrainingCalendarRequest, connection: ConnectionDep, user: AdminDep):
    connection.execute(
        """
        INSERT INTO public.training_calendar (day, kind, label) VALUES (%s, %s, %s)
        ON CONFLICT (day) DO UPDATE SET kind = EXCLUDED.kind, label = EXCLUDED.label
        """,
        (body.day, body.kind, body.label),
    )
    return {"success": True}


@app.delete("/admin/training-calendar/{day}")
def delete_training_day(day: date, connection: ConnectionDep, user: AdminDep):
    connection.execute("DELETE FROM public.training_calendar WHERE day = %s", (day,))
    return {"success": True}


@app.get("/admin/workspace")
def admin_workspace(request: Request, connection: ConnectionDep, user: AdminDep):
    participants = connection.execute(
        """
        SELECT id::text AS id, name, participant_code AS "participantCode",
               consented_at AS "consentedAt", enrolled_at AS "enrolledAt",
               (SELECT email FROM public.app_users WHERE id = participants.app_user_id AND is_active) AS email,
               EXISTS (SELECT 1 FROM public.face_templates ft WHERE ft.participant_id = participants.id)
                 AS "faceEnrolled"
        FROM public.participants
        ORDER BY name
        """
    ).fetchall()
    records = connection.execute(
        """
        SELECT id::text AS id, participant_id::text AS "participantId",
               attendance_date::text AS date, checked_in_at AS timestamp, method,
               capture_ciphertext IS NOT NULL AS "hasCapture"
        FROM public.attendance_records
        ORDER BY checked_in_at DESC
        """
    ).fetchall()
    requests = connection.execute(
        """
        SELECT id::text AS id, email, participant_code AS "participantCode",
               name, created_at AS "createdAt"
        FROM public.student_registration_requests
        ORDER BY created_at
        """
    ).fetchall()
    leave_requests = connection.execute(
        """
        SELECT l.id::text AS id, l.participant_id::text AS "participantId",
               p.name AS "participantName", p.participant_code AS "participantCode",
               l.leave_type AS "leaveType", l.start_date::text AS "startDate",
               l.end_date::text AS "endDate", l.note, l.status,
               l.created_at AS "createdAt"
        FROM public.student_leave_requests l
        JOIN public.participants p ON p.id = l.participant_id
        ORDER BY (l.status = 'pending') DESC, l.created_at DESC
        """
    ).fetchall()
    participants_with_photos = []
    for participant in participants:
        person = dict(participant)
        person["profilePhoto"] = encrypted_profile_photo(
            connection,
            UUID(person["id"]),
            request.app.state.settings["encryption_key"],
        )
        participants_with_photos.append(person)
    return {
        "participants": participants_with_photos,
        "records": records,
        "studentRegistrationRequests": requests,
        "leaveRequests": leave_requests,
        "calendar": training_calendar(connection),
    }


@app.post("/admin/registration-requests/{request_id}/approve", status_code=201)
def approve_student_registration(request_id: UUID, connection: ConnectionDep, user: AdminDep):
    try:
        with connection.transaction():
            request_row = connection.execute(
                """
                SELECT id, email, participant_code, name, password_hash
                FROM public.student_registration_requests
                WHERE id = %s
                FOR UPDATE
                """,
                (request_id,),
            ).fetchone()
            if not request_row:
                raise HTTPException(status_code=404, detail="Registration request not found.")
            if connection.execute(
                """
                SELECT 1 FROM public.participants
                WHERE lower(participant_code) = lower(%s)
                """,
                (request_row["participant_code"],),
            ).fetchone():
                raise HTTPException(status_code=409, detail="That student ID is already in the roster.")
            student = connection.execute(
                """
                INSERT INTO public.app_users (email, password_hash, role)
                VALUES (%s, %s, 'student')
                RETURNING id
                """,
                (request_row["email"], request_row["password_hash"]),
            ).fetchone()
            connection.execute(
                """
                INSERT INTO public.participants
                  (name, participant_code, app_user_id)
                VALUES (%s, %s, %s)
                """,
                (request_row["name"], request_row["participant_code"], student["id"]),
            )
            connection.execute(
                "DELETE FROM public.student_registration_requests WHERE id = %s",
                (request_id,),
            )
    except UniqueViolation as error:
        raise HTTPException(status_code=409, detail="The email or student ID is already in use.") from error
    return {"success": True}


@app.post("/admin/leave-requests/{request_id}/review")
def review_student_leave_request(
    request_id: UUID,
    body: LeaveReviewRequest,
    connection: ConnectionDep,
    user: AdminDep,
):
    with connection.transaction():
        result = connection.execute(
            """
            UPDATE public.student_leave_requests
            SET status = %s, reviewed_at = now(), reviewed_by = %s
            WHERE id = %s AND status = 'pending'
            """,
            (body.status, user["id"], request_id),
        )
        if result.rowcount == 0:
            exists = connection.execute(
                "SELECT 1 FROM public.student_leave_requests WHERE id = %s",
                (request_id,),
            ).fetchone()
            if not exists:
                raise HTTPException(status_code=404, detail="Leave request not found.")
            raise HTTPException(status_code=409, detail="This leave request has already been reviewed.")
    return {"success": True}


@app.delete("/admin/registration-requests/{request_id}")
def reject_student_registration(request_id: UUID, connection: ConnectionDep, user: AdminDep):
    result = connection.execute(
        "DELETE FROM public.student_registration_requests WHERE id = %s",
        (request_id,),
    )
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Registration request not found.")
    return {"success": True}


@app.delete("/admin/participants/{participant_id}")
def delete_participant(participant_id: UUID, connection: ConnectionDep, user: AdminDep):
    with connection.transaction():
        participant = connection.execute(
            "SELECT app_user_id FROM public.participants WHERE id = %s FOR UPDATE",
            (participant_id,),
        ).fetchone()
        if not participant:
            raise HTTPException(status_code=404, detail="Participant not found.")
        if participant["app_user_id"]:
            connection.execute(
                "UPDATE public.app_users SET is_active = FALSE WHERE id = %s",
                (participant["app_user_id"],),
            )
        connection.execute("DELETE FROM public.participants WHERE id = %s", (participant_id,))
    return {"success": True}


@app.delete("/admin/attendance/{record_id}")
def delete_attendance_record(record_id: UUID, connection: ConnectionDep, user: AdminDep):
    result = connection.execute("DELETE FROM public.attendance_records WHERE id = %s", (record_id,))
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Attendance record not found.")
    return {"success": True}


frontend_dist = Path(__file__).resolve().parents[2] / "dist"
if frontend_dist.is_dir():
    app.mount("/", StaticFiles(directory=frontend_dist, html=True), name="frontend")
else:
    logger.warning("Frontend build directory is missing; only the API will be served.")
