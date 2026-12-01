import math
import os
from datetime import date

from fastapi import HTTPException


def is_working_day(day: str, override: str | None) -> bool:
    return override == "working" if override else date.fromisoformat(day).weekday() < 5


def require_training_day(day: str, override: str | None) -> None:
    if not is_working_day(day, override):
        raise HTTPException(status_code=409, detail="There is no scheduled class today.")


def require_training_location(location) -> None:
    try:
        latitude = float(os.environ.get("TRAINING_LATITUDE", "18.0880625"))
        longitude = float(os.environ.get("TRAINING_LONGITUDE", "82.667453125"))
        radius = float(os.environ.get("TRAINING_RADIUS_METERS", "150"))
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180 and 0 < radius <= 5_000):
            raise ValueError
    except (KeyError, ValueError) as error:
        raise HTTPException(status_code=503, detail="The coaching-centre location has not been configured.") from error
    if location is None:
        raise HTTPException(status_code=422, detail="Allow location access to check in at the coaching centre.")
    lat1, lat2 = math.radians(latitude), math.radians(location.latitude)
    delta_lon = math.radians(location.longitude - longitude)
    a = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2
    distance = 12_742_000 * math.asin(math.sqrt(min(1, a)))
    if distance > radius:
        raise HTTPException(status_code=403, detail="Check in from the coaching centre.")
    accuracy_limit = radius + min(50, radius / 3)
    if location.accuracy > accuracy_limit:
        raise HTTPException(status_code=422, detail=(
            f"Your device reports ±{math.ceil(location.accuracy)} m accuracy. "
            f"Check-in requires accuracy of ±{accuracy_limit:g} m or better. "
            "Enable precise location and try near a window or outdoors. "
            "If it still fails, ask your teacher for help with face check-in."
        ))
