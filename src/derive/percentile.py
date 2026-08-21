"""PIT-safe time-series and cross-sectional percentiles."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from typing import Iterable

from src.core.value import Value
from src.derive.base import DerivedMetric, InputFact, build_metric
from src.derive.ranking_pool import SampleAssessment, assess_sample_size


class PercentileType(StrEnum):
    TIME_SERIES = "TIME_SERIES"
    CROSS_SECTION = "CROSS_SECTION"


@dataclass(frozen=True, slots=True)
class RankingObservation:
    symbol: str
    market: str
    template_id: str
    industry: str
    metric_id: str
    value: Value


@dataclass(frozen=True, slots=True)
class PercentileResult:
    metric: DerivedMetric
    percentile_type: PercentileType
    pool_name: str
    sample_size: int
    excluded_negative: int
    annotation: str | None


def time_series_percentile(
    current: Value,
    history: Iterable[Value],
    *,
    as_of: date,
    method_id: str,
    window_years: float,
    minimum_observations: int = 250,
    exclude_negative: bool = True,
) -> PercentileResult:
    if window_years <= 0:
        raise ValueError("window_years must be positive")
    cutoff = as_of - timedelta(days=round(window_years * 365.25))
    eligible = [item for item in history if cutoff <= item.as_of <= as_of]
    negative = sum(
        item.value is not None and item.value < 0
        for item in eligible
    )
    usable = [
        item for item in eligible
        if item.value is not None and (not exclude_negative or item.value >= 0)
    ]
    current_number = current.value
    if minimum_observations <= 0:
        raise ValueError("minimum_observations must be positive")
    result = None
    if (
        current_number is not None
        and (not exclude_negative or current_number >= 0)
        and len(usable) >= minimum_observations
    ):
        result = _midrank_percentile(float(current_number), [float(item.value) for item in usable])
    actual_years = (
        (as_of - min(item.as_of for item in usable)).days / 365.25
        if usable else 0.0
    )
    annotation = None if len(usable) >= minimum_observations else f"历史不足(N={len(usable)})"
    facts = [InputFact("current", current)] + [
        InputFact(f"history[{item.as_of.isoformat()}]", item) for item in eligible
    ]
    metric = build_metric(
        method_id,
        as_of=as_of,
        inputs=facts,
        result=result,
        unit="percentile",
        metadata={
            "percentile_type": PercentileType.TIME_SERIES.value,
            "window_years": window_years,
            "actual_years": actual_years,
            "minimum_observations": minimum_observations,
            "excluded_negative": negative if exclude_negative else 0,
        },
    )
    return PercentileResult(
        metric=metric,
        percentile_type=PercentileType.TIME_SERIES,
        pool_name=f"自身({len(usable)}个PIT样本)",
        sample_size=len(usable),
        excluded_negative=negative if exclude_negative else 0,
        annotation=annotation,
    )


def cross_sectional_percentile(
    target: RankingObservation,
    observations: Iterable[RankingObservation],
    *,
    as_of: date,
    pool_name: str,
    method_id: str,
    normal_minimum: int,
    caution_minimum: int,
    caution_label: str,
    industry_only: bool = False,
    exclude_negative: bool = True,
) -> PercentileResult:
    if target.value.as_of > as_of:
        raise ValueError(f"future target input violates PIT: {target.symbol}")
    candidates = []
    excluded_negative = 0
    for item in observations:
        if item.market != target.market or item.template_id != target.template_id:
            continue
        if item.metric_id != target.metric_id:
            continue
        if industry_only and item.industry != target.industry:
            continue
        if item.value.as_of > as_of:
            raise ValueError(f"future cross-sectional input violates PIT: {item.symbol}")
        if item.value.value is None:
            continue
        if exclude_negative and item.value.value < 0:
            excluded_negative += 1
            continue
        candidates.append(item)
    assessment = assess_sample_size(
        len(candidates),
        normal_minimum=normal_minimum,
        caution_minimum=caution_minimum,
        caution_label=caution_label,
    )
    result = None
    if assessment.usable and target.value.value is not None:
        if not exclude_negative or target.value.value >= 0:
            result = _midrank_percentile(
                float(target.value.value),
                [float(item.value.value) for item in candidates],
            )
    facts = [InputFact(f"target[{target.symbol}]", target.value)] + [
        InputFact(f"pool[{item.symbol}]", item.value) for item in candidates
    ]
    metric = build_metric(
        method_id,
        as_of=as_of,
        inputs=facts,
        result=result,
        unit="percentile",
        metadata={
            "percentile_type": PercentileType.CROSS_SECTION.value,
            "pool_name": pool_name,
            "sample_size": len(candidates),
            "market": target.market,
            "template_id": target.template_id,
            "industry": target.industry if industry_only else None,
            "excluded_negative": excluded_negative,
            "sample_disposition": assessment.disposition.value,
        },
    )
    return PercentileResult(
        metric=metric,
        percentile_type=PercentileType.CROSS_SECTION,
        pool_name=pool_name,
        sample_size=len(candidates),
        excluded_negative=excluded_negative,
        annotation=assessment.annotation,
    )


def _midrank_percentile(target: float, sample: list[float]) -> float:
    below = sum(item < target for item in sample)
    equal = sum(item == target for item in sample)
    return (below + 0.5 * equal) / len(sample)
