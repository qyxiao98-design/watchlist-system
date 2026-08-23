"""Three-stage earnings timeline built from existing calendar facts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Iterable, Mapping

import yaml

from src.core.calendar import CalendarDateFact, CalendarDateType
from src.core.value import Value
from src.earnings.beat_engine import BeatLabel


class TimelineStage(StrEnum):
    PREPARE = "PREPARE"
    RELEASE_DAY = "RELEASE_DAY"
    POST_RELEASE = "POST_RELEASE"


@dataclass(frozen=True, slots=True)
class PriorEarningsResult:
    report_period: date
    metric: str
    label: BeatLabel
    surprise_pct: Value | None


@dataclass(frozen=True, slots=True)
class PreEarningsContext:
    consensus: Mapping[str, Value]
    beat_history: tuple[PriorEarningsResult, ...]
    signal_score: Value | None
    previous_research_conclusion: str | None

    def __post_init__(self) -> None:
        if len(self.beat_history) > 8:
            raise ValueError("pre-earnings history is capped at the latest eight releases")


@dataclass(frozen=True, slots=True)
class EarningsTimelineItem:
    symbol: str
    event_date: date
    stage: TimelineStage
    date_type: CalendarDateType
    source: str
    source_url: str | None
    preparation: PreEarningsContext | None = None


class EarningsTimeline:
    """Classify existing earnings dates; this class never fetches or estimates dates."""

    def __init__(self, config_path: Path | str = Path("config/earnings.yaml")) -> None:
        config = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
        timeline = config["timeline"]
        self.prepare_days_before = int(timeline["prepare_days_before"])
        self.post_release_days = int(timeline["post_release_days"])

    def classify(
        self,
        symbol: str,
        fact: CalendarDateFact,
        *,
        as_of: date,
        preparation: PreEarningsContext | None = None,
    ) -> EarningsTimelineItem | None:
        offset = (as_of - fact.event_date).days
        if -self.prepare_days_before <= offset < 0:
            stage = TimelineStage.PREPARE
        elif offset == 0 and fact.date_type is CalendarDateType.ACTUAL:
            stage = TimelineStage.RELEASE_DAY
        elif 0 < offset <= self.post_release_days and fact.date_type is CalendarDateType.ACTUAL:
            stage = TimelineStage.POST_RELEASE
        else:
            return None
        return EarningsTimelineItem(
            symbol=symbol,
            event_date=fact.event_date,
            stage=stage,
            date_type=fact.date_type,
            source=fact.source,
            source_url=fact.source_url,
            preparation=preparation if stage is TimelineStage.PREPARE else None,
        )

    def schedule(
        self,
        facts: Iterable[tuple[str, CalendarDateFact]],
        *,
        as_of: date,
        preparation_by_symbol: dict[str, PreEarningsContext] | None = None,
    ) -> tuple[EarningsTimelineItem, ...]:
        contexts = preparation_by_symbol or {}
        items = (
            self.classify(
                symbol,
                fact,
                as_of=as_of,
                preparation=contexts.get(symbol),
            )
            for symbol, fact in facts
        )
        return tuple(item for item in items if item is not None)
