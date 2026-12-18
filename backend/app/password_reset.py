import hashlib
import hmac
import json
import logging
import os
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from threading import Lock
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

import jwt
from fastapi import HTTPException

logger = logging.getLogger(__name__)
RESET_ISSUER = "aarohan-password-reset"
RESET_MESSAGE = "If an active account uses that email, a password reset link will be sent."
INVALID_LINK = "This reset link is invalid, expired, or already used. Request a new one."
_sent_at: dict[str, float] = {}
_send_lock = Lock()


def reset_token_key(secret: str, password_hash: str) -> bytes:
    return hmac.digest(secret.encode(), f"{RESET_ISSUER}:{password_hash}".encode(), hashlib.sha256)


def issue_reset_token(user_id, password_hash: str, secret: str) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"sub": str(user_id), "iss": RESET_ISSUER, "exp": now + timedelta(minutes=20), "jti": uuid4().hex},
        reset_token_key(secret, password_hash),
        algorithm="HS256",
    )


def reset_subject(token: str) -> UUID:
    try:
        return UUID(jwt.decode(token, options={"verify_signature": False})["sub"])
    except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError, KeyError) as error:
        raise HTTPException(status_code=400, detail=INVALID_LINK) from error


def verify_reset_token(token: str, password_hash: str, secret: str) -> None:
    try:
        jwt.decode(token, reset_token_key(secret, password_hash), algorithms=["HS256"], issuer=RESET_ISSUER,
                   options={"require": ["sub", "exp", "jti"]})
    except jwt.InvalidTokenError as error:
        raise HTTPException(status_code=400, detail=INVALID_LINK) from error


def reset_origin() -> str:
    origin = (os.getenv("PASSWORD_RESET_ORIGIN") or os.getenv("RENDER_EXTERNAL_URL", "")).strip().rstrip("/")
    parsed = urlsplit(origin)
    local = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    if (
        not (os.getenv("BREVO_API_KEY", "").strip() or os.getenv("SMTP_HOST")) or not os.getenv("SMTP_FROM")
        or not parsed.hostname or parsed.path or parsed.query or parsed.fragment
        or parsed.username or parsed.password
        or not (parsed.scheme == "https" or parsed.scheme == "http" and local)
    ):
        raise HTTPException(status_code=503, detail="Password reset email is unavailable. Contact your administrator.")
    return origin


def send_reset_mail(email: str, token: str, origin: str) -> None:
    now = monotonic()
    with _send_lock:
        for address, sent in list(_sent_at.items()):
            if now - sent >= 60:
                del _sent_at[address]
        if email in _sent_at or len(_sent_at) >= 200:
            return
        _sent_at[email] = now

    subject = "Reset your Aarohan Attendance password"
    body = (
        f"Use this link to choose a new password within 20 minutes:\n\n{origin}/#reset={token}\n\n"
        "If you did not request a reset, you can ignore this email."
    )
    if api_key := os.getenv("BREVO_API_KEY", "").strip():
        send_brevo_reset_mail(api_key, email, subject, body)
        return

    stage = "message setup"
    try:
        message = EmailMessage()
        message["From"] = os.environ["SMTP_FROM"]
        message["To"] = email
        message["Subject"] = subject
        message.set_content(body)
        stage = "connection"
        with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "587")), timeout=10) as client:
            stage = "STARTTLS"
            client.starttls(context=ssl.create_default_context())
            if username := os.environ.get("SMTP_USERNAME"):
                stage = "authentication"
                client.login(username, os.environ.get("SMTP_PASSWORD", ""))
            stage = "message submission"
            client.send_message(message)
            stage = "connection close"
    except smtplib.SMTPResponseException as error:
        logger.warning("Password reset email failed during %s (SMTP %s).", stage, error.smtp_code)
    except smtplib.SMTPRecipientsRefused as error:
        codes = sorted({code for code, _ in error.recipients.values()})
        logger.warning("Password reset recipient refused (SMTP codes %s).", codes)
    except (OSError, ValueError) as error:
        logger.warning("Password reset email failed during %s (%s).", stage, type(error).__name__)


def send_brevo_reset_mail(api_key: str, email: str, subject: str, body: str) -> None:
    request = Request(
        "https://api.brevo.com/v3/smtp/email",
        data=json.dumps({
            "sender": {"email": os.environ["SMTP_FROM"], "name": "Aarohan Attendance"},
            "to": [{"email": email}],
            "subject": subject,
            "textContent": body,
        }).encode("utf-8"),
        headers={"api-key": api_key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=10):
            pass
    except HTTPError as error:
        logger.warning("Brevo password reset email failed (HTTP %s).", error.code)
    except (URLError, OSError, ValueError) as error:
        logger.warning("Brevo password reset email failed (%s).", type(error).__name__)
