import base64
import logging
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException

from app.security import decode_profile_photo

logger = logging.getLogger(__name__)


def encrypt_capture(photo: str | None, key: bytes) -> tuple[bytes, bytes]:
    if photo is None:
        raise HTTPException(status_code=422, detail="Take a photo during face check-in.")
    try:
        image = decode_profile_photo(photo)
    except ValueError as error:
        raise HTTPException(status_code=400, detail="The attendance JPEG could not be saved. Try scanning again.") from error
    nonce = os.urandom(12)
    return AESGCM(key).encrypt(nonce, image, b"attendance-capture"), nonce


def capture_data(row, key: bytes) -> dict[str, str]:
    if not row or row["capture_ciphertext"] is None:
        raise HTTPException(status_code=404, detail="No capture is available for this attendance record.")
    try:
        image = AESGCM(key).decrypt(row["capture_nonce"], row["capture_ciphertext"], b"attendance-capture")
    except InvalidTag as error:
        logger.error("An attendance capture could not be decrypted.")
        raise HTTPException(status_code=500, detail="The attendance capture could not be opened.") from error
    return {"imageData": "data:image/jpeg;base64," + base64.b64encode(image).decode("ascii")}
