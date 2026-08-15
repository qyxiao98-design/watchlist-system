"""Mandatory review state attached to every AI-generated research artifact."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime


@dataclass(frozen=True, slots=True)
class AIDraftState:
    """AI output remains a draft until a named human confirms it."""

    ai_draft: bool = True
    confirmed_by: str | None = None
    confirmed_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.ai_draft and (self.confirmed_by is not None or self.confirmed_at is not None):
            raise ValueError("an AI draft cannot carry confirmation metadata")
        if not self.ai_draft:
            if not self.confirmed_by or self.confirmed_at is None:
                raise ValueError("confirmed AI output requires reviewer and timestamp")
            if self.confirmed_at.tzinfo is None:
                raise ValueError("confirmed_at must be timezone-aware")

    def confirm(self, reviewer: str, confirmed_at: datetime) -> "AIDraftState":
        if not self.ai_draft:
            raise ValueError("confirmed AI output cannot be confirmed again")
        if not reviewer.strip():
            raise ValueError("reviewer is required")
        if confirmed_at.tzinfo is None:
            raise ValueError("confirmed_at must be timezone-aware")
        return replace(self, ai_draft=False, confirmed_by=reviewer, confirmed_at=confirmed_at)
