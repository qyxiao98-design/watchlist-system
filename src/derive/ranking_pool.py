"""Ranking-pool availability contracts established by the mandatory C1 probe."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Mapping

import yaml


class PoolLevel(StrEnum):
    """The three permitted ranking-pool levels, from broadest to fallback."""

    L1 = "L1"
    L2 = "L2"
    L3 = "L3"


class SampleDisposition(StrEnum):
    """Whether a ranking sample may be used by the later percentile layer."""

    NORMAL = "NORMAL"
    CAUTION = "CAUTION"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class SampleAssessment:
    sample_size: int
    disposition: SampleDisposition
    usable: bool
    annotation: str | None


@dataclass(frozen=True, slots=True)
class RankingPoolSelection:
    market: str
    level: PoolLevel
    name: str
    source_artifact: str
    l1_status: str
    l2_status: str


def assess_sample_size(
    sample_size: int,
    *,
    normal_minimum: int,
    caution_minimum: int,
    caution_label: str,
) -> SampleAssessment:
    """Apply configured C1 sample rules without calculating a percentile."""

    if sample_size < 0:
        raise ValueError("sample_size cannot be negative")
    if not 0 < caution_minimum <= normal_minimum:
        raise ValueError("sample thresholds must satisfy 0 < caution <= normal")
    if sample_size >= normal_minimum:
        return SampleAssessment(sample_size, SampleDisposition.NORMAL, True, None)
    if sample_size >= caution_minimum:
        return SampleAssessment(
            sample_size,
            SampleDisposition.CAUTION,
            True,
            caution_label.format(sample_size=sample_size),
        )
    return SampleAssessment(
        sample_size,
        SampleDisposition.UNAVAILABLE,
        False,
        f"样本量不足(N={sample_size});权重必须重分配",
    )


def load_ranking_pool_config(
    path: Path | str = Path("config/ranking_pools.yaml"),
) -> Mapping[str, object]:
    payload = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TypeError("ranking pool config must be a mapping")
    return payload


def configured_pool_selections(
    config: Mapping[str, object],
) -> dict[str, RankingPoolSelection]:
    markets = config.get("markets")
    if not isinstance(markets, dict):
        raise ValueError("ranking pool config requires markets")
    selections: dict[str, RankingPoolSelection] = {}
    for market, raw in markets.items():
        if not isinstance(raw, dict):
            raise TypeError(f"ranking pool market {market} must be a mapping")
        selections[str(market)] = RankingPoolSelection(
            market=str(market),
            level=PoolLevel(str(raw["selected_level"])),
            name=str(raw["selected_pool"]),
            source_artifact=str(raw["source_artifact"]),
            l1_status=str(raw["l1_status"]),
            l2_status=str(raw["l2_status"]),
        )
    return selections
