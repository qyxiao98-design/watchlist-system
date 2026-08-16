"""Provenance-bearing numeric value required by global rules G-1 through G-3."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Any


class Tier(StrEnum):
    """Source authority tier; lower numbers have higher authority."""

    T1 = "T1"
    T2 = "T2"
    T3 = "T3"
    T4 = "T4"


@dataclass(frozen=True, slots=True)
class Value:
    """A number plus the metadata needed to reproduce and audit it."""

    value: float | None
    source: str
    tier: Tier
    as_of: date
    fetched: datetime
    method: str
    currency: str | None = None
    unit: str | None = None
    source_url: str | None = None

    def __post_init__(self) -> None:
        if self.value is not None:
            if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
                raise TypeError("value must be a finite number or None")
            if not math.isfinite(float(self.value)):
                raise ValueError("value must be finite when present")
            object.__setattr__(self, "value", float(self.value))
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValueError("source is required")
        if not isinstance(self.tier, Tier):
            raise TypeError("tier must be a Tier")
        if isinstance(self.as_of, datetime) or not isinstance(self.as_of, date):
            raise TypeError("as_of must be a date")
        if not isinstance(self.fetched, datetime) or self.fetched.tzinfo is None:
            raise ValueError("fetched must be a timezone-aware datetime")
        if not isinstance(self.method, str) or not self.method.strip():
            raise ValueError("method is required")
        for field_name in ("currency", "unit", "source_url"):
            field_value = getattr(self, field_name)
            if field_value is not None and (not isinstance(field_value, str) or not field_value.strip()):
                raise ValueError(f"{field_name} must be a non-empty string or None")

    def to_record(self) -> dict[str, Any]:
        """Return a persistence-safe record without dropping provenance."""

        return {
            "value": self.value,
            "source": self.source,
            "tier": self.tier.value,
            "as_of": self.as_of.isoformat(),
            "fetched": self.fetched.isoformat(),
            "method": self.method,
            "currency": self.currency,
            "unit": self.unit,
            "source_url": self.source_url,
        }

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> Value:
        """Rehydrate a value without discarding any provenance field."""

        return cls(
            value=record.get("value"),
            source=str(record["source"]),
            tier=Tier(str(record["tier"])),
            as_of=date.fromisoformat(str(record["as_of"])),
            fetched=datetime.fromisoformat(str(record["fetched"])),
            method=str(record["method"]),
            currency=record.get("currency"),
            unit=record.get("unit"),
            source_url=record.get("source_url"),
        )
