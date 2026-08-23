"""Deterministic actual-versus-consensus rules; no AI is used here."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Mapping

import yaml

from src.core.value import Tier, Value


class EarningsVersion(StrEnum):
    FULL = "完整"
    DEGRADED = "降级"


class BeatLabel(StrEnum):
    BEAT = "BEAT"
    IN_LINE = "IN_LINE"
    MISS = "MISS"


@dataclass(frozen=True, slots=True)
class MetricObservation:
    actual: Value
    consensus: Value | None = None
    yoy_pct: Value | None = None
    qoq_pct: Value | None = None


@dataclass(frozen=True, slots=True)
class MetricAssessment:
    metric: str
    version: EarningsVersion
    actual: Value
    consensus: Value | None
    surprise_pct: Value | None
    absolute_difference: Value | None
    label: BeatLabel | None
    yoy_pct: Value | None
    qoq_pct: Value | None

    @property
    def has_beat_miss_conclusion(self) -> bool:
        return self.label is not None


@dataclass(frozen=True, slots=True)
class EarningsAssessment:
    ticker: str
    market: str
    report_period: date
    disclosure_date: date
    used_on: date
    version: EarningsVersion
    metrics: Mapping[str, MetricAssessment]

    @property
    def baseline_available(self) -> bool:
        return any(
            item.consensus is not None and item.consensus.value is not None
            for item in self.metrics.values()
        )


class BeatEngine:
    """Apply configured arithmetic rules to typed facts and consensus values."""

    def __init__(self, config_path: Path | str = Path("config/earnings.yaml")) -> None:
        self.config = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
        rule = self.config["beat_engine"]
        self.in_line_tolerance_pct = float(rule["in_line_tolerance_pct"])
        self.zero_estimate_tolerance = float(rule["zero_estimate_absolute_tolerance"])
        self.method = str(rule["method"])

    def assess(
        self,
        *,
        ticker: str,
        market: str,
        report_period: date,
        disclosure_date: date,
        used_on: date,
        observations: Mapping[str, MetricObservation],
    ) -> EarningsAssessment:
        if used_on < disclosure_date:
            raise ValueError("PIT violation: earnings result used before disclosure date")
        metrics = {
            name: self._assess_metric(
                name,
                observation,
                market=market,
                disclosure_date=disclosure_date,
            )
            for name, observation in observations.items()
        }
        version = (
            EarningsVersion.FULL
            if metrics and all(item.version is EarningsVersion.FULL for item in metrics.values())
            else EarningsVersion.DEGRADED
        )
        return EarningsAssessment(
            ticker=ticker,
            market=market,
            report_period=report_period,
            disclosure_date=disclosure_date,
            used_on=used_on,
            version=version,
            metrics=metrics,
        )

    def factor_value(
        self,
        assessment: EarningsAssessment,
        *,
        metric: str | None = None,
    ) -> Value:
        factor = self.config["factor"]
        selected = metric or str(factor["metric"])
        if (
            assessment.market not in set(factor["eligible_markets"])
            or selected not in assessment.metrics
            or assessment.metrics[selected].version.value
            != str(factor["required_market_version"])
        ):
            return _derived_value(
                None,
                assessment.disclosure_date,
                "earnings.expectation_gap.unavailable.v1",
                "percent",
            )
        surprise = assessment.metrics[selected].surprise_pct
        return surprise or _derived_value(
            None,
            assessment.disclosure_date,
            "earnings.expectation_gap.unavailable.v1",
            "percent",
        )

    def _market_version(self, market: str, has_baseline: bool) -> EarningsVersion:
        try:
            policy = self.config["market_versions"][market]
        except KeyError as exc:
            raise ValueError(f"unsupported earnings market: {market}") from exc
        key = "with_consensus" if has_baseline else "without_consensus"
        return EarningsVersion(str(policy[key]))

    def _assess_metric(
        self,
        metric: str,
        observation: MetricObservation,
        *,
        market: str,
        disclosure_date: date,
    ) -> MetricAssessment:
        consensus = observation.consensus
        if consensus is not None and consensus.as_of > disclosure_date:
            raise ValueError("PIT violation: consensus snapshot postdates disclosure")
        actual_number = observation.actual.value
        consensus_number = consensus.value if consensus is not None else None
        version = self._market_version(
            market,
            consensus_number is not None,
        )
        allow_conclusion = version is EarningsVersion.FULL
        if not allow_conclusion or actual_number is None or consensus_number is None:
            return MetricAssessment(
                metric, version, observation.actual, consensus, None, None, None,
                observation.yoy_pct, observation.qoq_pct,
            )

        difference = actual_number - consensus_number
        surprise = (
            difference / abs(consensus_number) * 100
            if consensus_number != 0 else None
        )
        comparison = surprise if surprise is not None else difference
        tolerance = (
            self.in_line_tolerance_pct
            if surprise is not None else self.zero_estimate_tolerance
        )
        if comparison > tolerance:
            label = BeatLabel.BEAT
        elif comparison < -tolerance:
            label = BeatLabel.MISS
        else:
            label = BeatLabel.IN_LINE
        return MetricAssessment(
            metric=metric,
            version=version,
            actual=observation.actual,
            consensus=consensus,
            surprise_pct=_derived_value(
                surprise, disclosure_date, self.method, "percent"
            ),
            absolute_difference=_derived_value(
                difference, disclosure_date, self.method, observation.actual.unit
            ),
            label=label,
            yoy_pct=observation.yoy_pct,
            qoq_pct=observation.qoq_pct,
        )


def _derived_value(
    value: float | None,
    as_of: date,
    method: str,
    unit: str | None,
) -> Value:
    return Value(
        value=value,
        source="derived:earnings-rule-engine",
        tier=Tier.T3,
        as_of=as_of,
        fetched=datetime.now(timezone.utc),
        method=method,
        unit=unit,
    )
