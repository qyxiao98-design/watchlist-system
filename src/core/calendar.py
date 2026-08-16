"""Typed calendar facts that keep estimates out of factual calculations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from src.core.value import Tier, Value


class CalendarDateType(StrEnum):
    ACTUAL = "ACTUAL"
    ESTIMATED = "ESTIMATED"


@dataclass(frozen=True, slots=True)
class CalendarDateFact:
    event_date: date
    date_type: CalendarDateType
    source: str
    tier: Tier
    fetched: datetime
    method: str
    source_url: str | None = None
    rationale: str | None = None
    announcement_published_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.event_date, date) or isinstance(self.event_date, datetime):
            raise TypeError("event_date must be a date")
        if not isinstance(self.date_type, CalendarDateType):
            raise TypeError("date_type must be CalendarDateType")
        if not self.source.strip() or not self.method.strip():
            raise ValueError("source and method are required")
        if self.fetched.tzinfo is None:
            raise ValueError("fetched must be timezone-aware")
        if self.date_type is CalendarDateType.ESTIMATED and not (self.rationale or "").strip():
            raise ValueError("ESTIMATED dates require a visible rationale")
        if self.announcement_published_at is not None and self.announcement_published_at.tzinfo is None:
            raise ValueError("announcement_published_at must be timezone-aware")

    def to_actual_value(self) -> Value:
        """Expose only factual dates to the ordinary Value/calculation path."""

        if self.date_type is not CalendarDateType.ACTUAL:
            raise TypeError("ESTIMATED calendar dates cannot enter calculations")
        return Value(
            float(self.event_date.strftime("%Y%m%d")), self.source, self.tier,
            self.event_date, self.fetched, self.method, unit="YYYYMMDD",
            source_url=self.source_url,
        )
