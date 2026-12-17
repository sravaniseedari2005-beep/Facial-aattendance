import base64
import binascii
import json
import math
import os
from datetime import datetime, time, timedelta, timezone
from typing import Any
from uuid import UUID

import jwt
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pwdlib import PasswordHash

password_hash = PasswordHash.recommended()
_dummy_password_hash = password_hash.hash("invalid-login-timing-only")
TOKEN_ISSUER = "aarohan-attendance"
TOKEN_LIFETIME = timedelta(hours=8)
DESCRIPTOR_LENGTH = 128


def decode_profile_photo(image_data: str) -> bytes:
    prefix = "data:image/jpeg;base64,"
    if not image_data.startswith(prefix):
        raise ValueError("Profile photos must be a JPEG image.")
    try:
        image = base64.b64decode(image_data[len(prefix):], validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError("The profile photo could not be decoded.") from error
    if not image.startswith(b"\xff\xd8\xff") or len(image) > 24_000:
        raise ValueError("Use a JPEG profile photo no larger than 24 KB.")
    return image


def create_password_hash(password: str) -> str:
    return password_hash.hash(password)


def verify_password(password: str, stored_hash: str | None) -> bool:
    return password_hash.verify(password, stored_hash or _dummy_password_hash)


def required_settings() -> dict[str, Any]:
    database_url = os.environ.get("DATABASE_URL", "").strip()
    jwt_secret = os.environ.get("JWT_SECRET_KEY", "")
    encryption_key_text = os.environ.get("BIOMETRIC_ENCRYPTION_KEY", "")
    origins = tuple(
        origin.strip().rstrip("/")
        for origin in [*os.environ.get("APP_ORIGINS", "").split(","), os.getenv("RENDER_EXTERNAL_URL", "")]
        if origin.strip()
    )
    if not database_url:
        raise RuntimeError("DATABASE_URL is required.")
    if len(jwt_secret.encode("utf-8")) < 32:
        raise RuntimeError("JWT_SECRET_KEY must contain at least 32 bytes.")
    if not origins:
        raise RuntimeError("APP_ORIGINS must contain at least one trusted frontend origin.")
    try:
        encryption_key = base64.b64decode(encryption_key_text, validate=True)
    except (ValueError, binascii.Error) as error:
        raise RuntimeError("BIOMETRIC_ENCRYPTION_KEY must be base64-encoded key material.") from error
    if len(encryption_key) != 32:
        raise RuntimeError("BIOMETRIC_ENCRYPTION_KEY must decode to exactly 32 bytes.")
    return {
        "database_url": database_url,
        "jwt_secret": jwt_secret,
        "encryption_key": encryption_key,
        "app_origins": origins,
    }


def issue_access_token(user_id: UUID, secret: str) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": str(user_id),
            "iss": TOKEN_ISSUER,
            "iat": now,
            "exp": now + TOKEN_LIFETIME,
        },
        secret,
        algorithm="HS256",
    )


def read_access_token(token: str, secret: str) -> UUID:
    payload = jwt.decode(token, secret, algorithms=["HS256"], issuer=TOKEN_ISSUER)
    return UUID(payload["sub"])


def validate_descriptor(value: Any) -> list[float]:
    if (
        not isinstance(value, list)
        or len(value) != DESCRIPTOR_LENGTH
        or any(
            isinstance(item, bool)
            or not isinstance(item, (int, float))
            or not math.isfinite(item)
            or abs(item) > 5
            for item in value
        )
    ):
        raise ValueError("Invalid face descriptor.")
    return [float(item) for item in value]


def encrypt_descriptor(descriptor: list[float], key: bytes) -> tuple[bytes, bytes]:
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, json.dumps(descriptor).encode("utf-8"), None)
    return ciphertext, nonce


def decrypt_descriptor(ciphertext: bytes, nonce: bytes, key: bytes) -> list[float]:
    decoded = json.loads(AESGCM(key).decrypt(nonce, ciphertext, None))
    return validate_descriptor(decoded)


def euclidean_distance(left: list[float], right: list[float]) -> float:
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(left, right, strict=True)))


def is_attendance_time_open(local_now: datetime) -> bool:
    return time(13, 30) <= local_now.time() <= time(16, 0, 59, 999999)
