from datetime import date, datetime, time
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from medcare.notification_rules import NotificationRules, Role

Locale = Literal["ru", "uz-Latn", "uz-Cyrl"]
PatientName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
MedicationName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Directions = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Stock = Annotated[int, Field(ge=0, le=1_000_000)]
PageSize = Annotated[int, Field(ge=1, le=100)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class View(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Preferences(Input):
    locale: Locale
    private_notices: bool
    senior_mode: bool
    theme: Literal["system", "light", "dark"] = "system"
    timezone: str = "Asia/Tashkent"

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        return NotificationRules.timezone_exists(value)


class PatientInput(Input):
    name: PatientName
    avatar: Annotated[str, StringConstraints(max_length=12)] | None = None


class PatientView(View):
    id: UUID
    name: str
    can_manage: bool
    avatar: str | None = None
    role: str = "MEMBER"
    has_photo: bool = False
    sharing_allowed: bool = True


class SharingInput(Input):
    allowed: bool


class ReminderRecipientInput(Input):
    telegram_id: Annotated[int, Field(gt=0, le=2**52 - 1)]


class InviteInput(Input):
    notify: bool = False
    telegram_id: Annotated[int, Field(gt=0, le=2**52 - 1)] | None = None
    role: Role = "MEMBER"


class AcceptInput(Input):
    code: Annotated[str, StringConstraints(pattern=r"^[\w-]{43}$")]
    name: PatientName | None = None


class MedicationInput(Input):
    name: MedicationName
    stock: Stock | None = None


class StockInput(Input):
    stock: Stock | None


class MedicationView(View):
    id: UUID
    name: str
    stock: int | None


class PrescriptionInput(Input):
    directions: Directions


class PrescriptionView(View):
    id: UUID
    medication_id: UUID
    directions: str


class ScheduleInput(Input):
    local_time: time
    timezone: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    days: Annotated[list[Annotated[int, Field(ge=0, le=6)]], Field(min_length=1, max_length=7)]
    repeat: bool = True

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Unknown IANA timezone") from exc
        return value

    @field_validator("local_time")
    @classmethod
    def valid_clock(cls, value: time) -> time:
        if value.tzinfo is not None or value.second or value.microsecond:
            raise ValueError("Expected local hours and minutes")
        return value


class ScheduleView(View):
    id: UUID
    prescription_id: UUID
    local_time: time
    timezone: str
    days: int
    repeat: bool
    active: bool
    next_due_at: datetime


class DailyScheduleInput(Input):
    name: MedicationName
    times: Annotated[list[time], Field(min_length=1, max_length=12)]
    timezone: Annotated[str, StringConstraints(min_length=1, max_length=80)]

    @field_validator("times")
    @classmethod
    def distinct_clocks(cls, values: list[time]) -> list[time]:
        if len(set(values)) != len(values):
            raise ValueError("Expected distinct times")
        return [ScheduleInput.valid_clock(value) for value in values]

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        return ScheduleInput.valid_timezone(value)


class ReminderView(ScheduleView):
    medication_name: str


class DoseView(View):
    id: UUID
    schedule_id: UUID
    due_at: datetime
    taken_at: datetime | None
    status: str = "PENDING"
    confirmed_by: UUID | None = None
    actual_at: datetime | None = None
    comment: str | None = None


class DoseHistoryView(DoseView):
    medication_id: UUID
    medication_name: str
    confirmed_name: str | None = None


class MemberInput(Input):
    role: Role
    rules: NotificationRules


class DoseAction(Input):
    status: Literal["TAKEN", "MISSED", "NEEDS_REVIEW", "CANCELLED"] = "TAKEN"
    actual_at: AwareDatetime | None = None
    comment: Annotated[str, StringConstraints(max_length=300)] | None = None


class CourseInput(DailyScheduleInput):
    dosage: Annotated[str, StringConstraints(max_length=60)] | None = None
    unit: Annotated[str, StringConstraints(max_length=40)] | None = None
    food: Annotated[str, StringConstraints(max_length=120)] | None = None
    comment: Annotated[str, StringConstraints(max_length=300)] | None = None
    active: bool = True
    starts_on: date | None = None
    ends_on: date | None = None
    days: Annotated[list[Annotated[int, Field(ge=0, le=6)]], Field(min_length=1, max_length=7)] = (
        Field(default_factory=lambda: list(range(7)))
    )
    repeat_minutes: Annotated[int, Field(ge=5, le=110)] | None = None
    repeat_count: Annotated[int, Field(ge=1, le=3)] = 1
    recipient_days: (
        Annotated[dict[UUID, Annotated[int, Field(ge=0, le=127)]], Field(max_length=10)] | None
    ) = None

    @model_validator(mode="after")
    def valid_dates(self):
        if self.starts_on and self.ends_on and self.starts_on > self.ends_on:
            raise ValueError("Invalid course dates")
        return self


class DiaryInput(Input):
    note: Note


class DiaryView(View):
    id: UUID
    note: str
    created_at: datetime
