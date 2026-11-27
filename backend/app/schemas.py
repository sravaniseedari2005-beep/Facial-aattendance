from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator


class EmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized.count("@") != 1 or any(character.isspace() for character in normalized):
            raise ValueError("Enter a valid email address.")
        return normalized


class LoginRequest(EmailRequest):
    password: str = Field(min_length=1, max_length=128)


class NewPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=2048)
    password: str = Field(min_length=12, max_length=128)


class StudentRegistrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    participantCode: str = Field(min_length=1, max_length=40)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=12, max_length=128)

    @field_validator("name", "participantCode")
    @classmethod
    def trim_required_values(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("This field is required.")
        return normalized

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized.count("@") != 1 or any(character.isspace() for character in normalized):
            raise ValueError("Enter a valid email address.")
        return normalized


class StudentProfilePhotoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    imageData: str = Field(min_length=30, max_length=32_768)
    consented: bool
    consentVersion: str


class StudentFaceEnrollmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    descriptor: list[float]
    consented: bool
    consentVersion: str
    profilePhoto: StudentProfilePhotoRequest | None = None


class StudentLeaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    leaveType: Literal["Sick leave", "Personal leave", "Family responsibility", "Other"]
    startDate: date
    endDate: date
    note: str = Field(default="", max_length=500)

    @field_validator("endDate")
    @classmethod
    def valid_leave_range(cls, value: date, info: ValidationInfo):
        start = info.data.get("startDate")
        if start is not None and (value < start or (value - start).days > 30):
            raise ValueError("Choose an end date within 31 days of the start date.")
        return value

    @field_validator("note")
    @classmethod
    def trim_note(cls, value: str) -> str:
        return value.strip()


class LeaveReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["approved", "declined"]


class TrainingCalendarRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    day: date
    kind: Literal["working", "holiday"]
    label: str = Field(min_length=1, max_length=100)


class CheckInLocation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy: float = Field(ge=0, le=100_000)


class FaceDescriptorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    descriptor: list[float]


class StudentCheckInRequest(FaceDescriptorRequest):
    location: CheckInLocation | None = None
    capturePhoto: str = Field(min_length=30, max_length=32_768)


class AttendanceAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    capturePhoto: str | None = Field(default=None, min_length=30, max_length=32_768)

    action: Literal["enroll", "face-checkin", "manual-checkin", "delete-all"]
    name: str | None = Field(default=None, max_length=80)
    participantCode: str | None = Field(default=None, max_length=40)
    descriptor: list[float] | None = None
    consented: bool | None = None
    consentVersion: str | None = None
    participantId: str | None = None
