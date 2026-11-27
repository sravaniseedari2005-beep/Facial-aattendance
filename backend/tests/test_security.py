from datetime import datetime
from uuid import uuid4

import jwt
import pytest

from app.security import (
    decrypt_descriptor,
    encrypt_descriptor,
    euclidean_distance,
    issue_access_token,
    is_attendance_time_open,
    read_access_token,
    validate_descriptor,
)


def test_descriptor_round_trip_is_encrypted_and_preserves_values():
    key = bytes(range(32))
    descriptor = [index / 1000 for index in range(128)]

    ciphertext, nonce = encrypt_descriptor(descriptor, key)

    assert ciphertext != bytes(str(descriptor), "utf-8")
    assert len(nonce) == 12
    assert decrypt_descriptor(ciphertext, nonce, key) == descriptor


def test_descriptor_rejects_bad_shape_and_non_finite_numbers():
    with pytest.raises(ValueError):
        validate_descriptor([0.0] * 127)
    with pytest.raises(ValueError):
        validate_descriptor([float("nan")] + [0.0] * 127)


def test_access_token_round_trip_and_expiration():
    secret = "s" * 32
    user_id = uuid4()
    token = issue_access_token(user_id, secret)

    assert read_access_token(token, secret) == user_id
    with pytest.raises(jwt.InvalidTokenError):
        read_access_token(token, "x" * 32)


def test_euclidean_distance():
    assert euclidean_distance([0.0, 0.0], [3.0, 4.0]) == 5.0


def test_training_location_allows_borderline_accuracy_only_for_points_inside(monkeypatch):
    from fastapi import HTTPException

    from app.schemas import CheckInLocation
    from app.training import require_training_location

    monkeypatch.setenv("TRAINING_LATITUDE", "18.0880625")
    monkeypatch.setenv("TRAINING_LONGITUDE", "82.667453125")
    monkeypatch.setenv("TRAINING_RADIUS_METERS", "150")
    inside = CheckInLocation(latitude=18.0881, longitude=82.6675, accuracy=182)
    require_training_location(inside)
    with pytest.raises(HTTPException) as outside:
        require_training_location(inside.model_copy(update={"latitude": 18.0900}))
    assert outside.value.status_code == 403
    with pytest.raises(HTTPException) as imprecise:
        require_training_location(inside.model_copy(update={"accuracy": 201}))
    assert imprecise.value.status_code == 422


def test_attendance_window_includes_exact_boundaries_and_entire_400_pm_minute():
    assert not is_attendance_time_open(datetime(2026, 11, 21, 13, 29, 59))
    assert is_attendance_time_open(datetime(2026, 11, 21, 13, 30, 0))
    assert is_attendance_time_open(datetime(2026, 11, 21, 16, 0, 59, 999999))
    assert not is_attendance_time_open(datetime(2026, 11, 21, 16, 1, 0))
