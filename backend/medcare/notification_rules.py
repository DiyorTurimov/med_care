from datetime import date, datetime, time
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, BaseModel, Field, field_validator, model_validator

Role = Literal["ADMIN", "PATIENT", "MEMBER", "HELPER"]


class Window(BaseModel):
    start: time
    end: time

    @model_validator(mode="after")
    def local_interval(self):
        if any(
            clock.tzinfo or clock.second or clock.microsecond for clock in (self.start, self.end)
        ):
            raise ValueError("Expected local hours and minutes")
        if self.end <= self.start:
            raise ValueError("End must follow start")
        return self


Windows = Annotated[list[Window], Field(max_length=8)]


class NotificationRules(BaseModel):
    mode: Literal["ALWAYS", "SCHEDULED", "DISABLED"] = "ALWAYS"
    timezone: str = "Asia/Tashkent"
    week: Annotated[dict[Annotated[int, Field(ge=0, le=6)], Windows], Field(max_length=7)] = Field(
        default_factory=dict
    )
    overrides: Annotated[dict[date, Windows], Field(max_length=31)] = Field(default_factory=dict)
    pause_until: AwareDatetime | None = None
    vacation_start: date | None = None
    vacation_end: date | None = None

    @field_validator("timezone")
    @classmethod
    def timezone_exists(cls, value):
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Unknown time zone") from exc
        return value

    @model_validator(mode="after")
    def vacation_range(self):
        if self.vacation_start and self.vacation_end and self.vacation_start > self.vacation_end:
            raise ValueError("Invalid vacation dates")
        return self

    def allows(self, instant: datetime) -> bool:
        local = instant.astimezone(ZoneInfo(self.timezone))
        day = local.date()
        if self.mode == "DISABLED" or (self.pause_until and instant < self.pause_until):
            return False
        if (
            self.vacation_start
            and self.vacation_end
            and self.vacation_start <= day <= self.vacation_end
        ):
            return False
        windows = self.overrides.get(day)
        if windows is None:
            if self.mode == "ALWAYS":
                return True
            windows = self.week.get(local.weekday(), [])
        return any(window.start <= local.time() < window.end for window in windows)


class RulePreview(BaseModel):
    at: AwareDatetime
    rules: NotificationRules
