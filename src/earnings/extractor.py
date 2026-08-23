"""Validated AI extraction drafts with exact source-number matching."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Mapping

from src.core.ai import AIDraftState
from src.core.value import Value


_NUMBER_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_])(?:US\$|HK\$|RMB|[$¥€£])?[+-]?"
    r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
    r"(?:%|bps|bp|x|倍|亿元|万元|million|billion)?",
    re.IGNORECASE,
)
_FORBIDDEN_JUDGMENTS = re.compile(r"超预期|不及预期|\bbeat\b|\bmiss\b", re.IGNORECASE)


class UntraceableNumberError(ValueError):
    pass


class AIJudgmentBoundaryError(ValueError):
    pass


class GuidanceDirection(StrEnum):
    UP = "UP"
    MAINTAINED = "MAINTAINED"
    DOWN = "DOWN"


@dataclass(frozen=True, slots=True)
class ExtractedFact:
    field: str
    source_literal: str
    value: Value


@dataclass(frozen=True, slots=True)
class AIExtractionDraft:
    source_text: str
    summary: str
    facts: Mapping[str, ExtractedFact]
    review: AIDraftState = AIDraftState()

    @classmethod
    def create(
        cls,
        *,
        source_text: str,
        summary: str,
        facts: Mapping[str, ExtractedFact],
    ) -> "AIExtractionDraft":
        if _FORBIDDEN_JUDGMENTS.search(summary):
            raise AIJudgmentBoundaryError("AI draft cannot make beat/miss judgments")
        unmatched = unmatched_numeric_tokens(summary, source_text)
        if unmatched:
            raise UntraceableNumberError(
                "AI summary contains source-unmatched number(s): " + ", ".join(unmatched)
            )
        missing_literals = [
            item.source_literal
            for item in facts.values()
            if not item.source_literal or item.source_literal not in source_text
        ]
        if missing_literals:
            raise UntraceableNumberError(
                "extracted fact literal absent from source: " + ", ".join(missing_literals)
            )
        mismatched_values = [
            item.field
            for item in facts.values()
            if not _literal_matches_value(item.source_literal, item.value)
        ]
        if mismatched_values:
            raise UntraceableNumberError(
                "extracted value does not match its source literal: "
                + ", ".join(mismatched_values)
            )
        return cls(source_text=source_text, summary=summary, facts=dict(facts))

    @property
    def ai_draft(self) -> bool:
        return self.review.ai_draft

    @property
    def number_traceable(self) -> bool:
        return not unmatched_numeric_tokens(self.summary, self.source_text) and all(
            item.source_literal in self.source_text for item in self.facts.values()
        )

    def confirm(self, reviewer: str, confirmed_at: datetime) -> "AIExtractionDraft":
        return replace(self, review=self.review.confirm(reviewer, confirmed_at))


@dataclass(frozen=True, slots=True)
class GuidanceDraft:
    source_text: str
    source_excerpt: str
    proposed_direction: GuidanceDirection
    rationale: str
    review: AIDraftState = AIDraftState()

    def __post_init__(self) -> None:
        if not self.source_excerpt or self.source_excerpt not in self.source_text:
            raise ValueError("guidance excerpt must be an exact source passage")
        unmatched = unmatched_numeric_tokens(self.rationale, self.source_text)
        if unmatched:
            raise UntraceableNumberError(
                "guidance rationale contains source-unmatched number(s): "
                + ", ".join(unmatched)
            )
        if _FORBIDDEN_JUDGMENTS.search(self.rationale):
            raise AIJudgmentBoundaryError("AI guidance draft cannot make beat/miss judgments")

    @property
    def direction_human_confirmed(self) -> bool:
        return not self.review.ai_draft

    def confirm(self, reviewer: str, confirmed_at: datetime) -> "GuidanceDraft":
        return replace(self, review=self.review.confirm(reviewer, confirmed_at))


def numeric_tokens(text: str) -> tuple[str, ...]:
    return tuple(match.group(0) for match in _NUMBER_TOKEN.finditer(text))


def unmatched_numeric_tokens(summary: str, source_text: str) -> tuple[str, ...]:
    source_tokens = set(numeric_tokens(source_text))
    return tuple(sorted({token for token in numeric_tokens(summary) if token not in source_tokens}))


def _literal_matches_value(literal: str, value: Value) -> bool:
    tokens = numeric_tokens(literal)
    if len(tokens) != 1 or value.value is None:
        return False
    match = re.search(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", tokens[0])
    if match is None:
        return False
    number = float(match.group(0).replace(",", ""))
    return abs(number - value.value) <= 1e-12
