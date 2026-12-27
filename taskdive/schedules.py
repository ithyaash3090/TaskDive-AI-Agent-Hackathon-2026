"""Recurring tasks and drafts use the PC's local wall clock."""

from calendar import monthrange
from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, NaiveDatetime, model_validator

# Native schedule.launch stores 0 for reminders and 1 for automatic tasks.
REVIEW = 2


class Recurrence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repeat: Literal["hourly", "daily", "weekdays", "weekly", "monthly", "custom"]
    start: NaiveDatetime
    end: date | None = None
    days: int = Field(default=1, ge=1, le=365)

    def next_at(self, earliest: datetime) -> datetime | None:
        """Find the first occurrence at or after earliest, skipping missed intervals."""
        start = self.start
        target = max(start, earliest)
        if self.repeat == "monthly":
            index = target.year * 12 + target.month - 1
            while True:
                year, month = divmod(index, 12)
                if year > 9999:
                    return None
                day = min(start.day, monthrange(year, month + 1)[1])
                due = start.replace(year=year, month=month + 1, day=day)
                if due >= target:
                    break
                index += 1
        else:
            days = {"weekly": 7, "custom": self.days}.get(self.repeat, 1)
            step = (
                timedelta(hours=1) if self.repeat == "hourly" else timedelta(days=days)
            )
            due = start + ((target - start) // step) * step
            try:
                if due < target:
                    due += step
                if self.repeat == "weekdays" and due.weekday() >= 5:
                    due += timedelta(days=7 - due.weekday())
            except OverflowError:
                return None
        return None if self.end and due.date() > self.end else due


class Schedule(Recurrence):
    """Workflows drafts use minute precision and require a review."""

    command: str = Field(min_length=1, max_length=800)
    repeat: Literal["once", "hourly", "daily", "weekdays", "weekly", "monthly", "custom"]

    def next_at(self, earliest: datetime) -> datetime | None:
        if self.repeat == "once":
            return self.start if self.start >= earliest else None
        return super().next_at(earliest)

    @model_validator(mode="after")
    def validate_fields(self):
        if not self.command.strip() or not self.command.isprintable():
            raise ValueError("Use a single line of text.")
        if self.start.tzinfo or self.start.second or self.start.microsecond:
            raise ValueError("Use local time to the minute.")
        if self.end and self.end < self.start.date():
            raise ValueError("End date precedes start.")
        return self
