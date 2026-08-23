"""Post-earnings reaction quadrants with explicit full/degraded semantics."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import yaml

from src.core.value import Value
from src.earnings.beat_engine import BeatLabel, EarningsVersion


class PriceReaction(StrEnum):
    UP = "UP"
    FLAT = "FLAT"
    DOWN = "DOWN"


class Direction(StrEnum):
    IMPROVED = "IMPROVED"
    FLAT = "FLAT"
    DECLINED = "DECLINED"


@dataclass(frozen=True, slots=True)
class QuadrantResult:
    version: EarningsVersion
    financial_axis: str
    price_reaction: PriceReaction
    high_priority: bool
    approximate: bool


class EarningsQuadrant:
    def __init__(self, config_path: Path | str = Path("config/earnings.yaml")) -> None:
        config = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
        self.flat_tolerance = float(config["quadrant"]["price_flat_tolerance_pct"])

    def full(self, outcome: BeatLabel, price_change_pct: Value) -> QuadrantResult:
        reaction = self._reaction(price_change_pct)
        high_priority = (
            outcome is BeatLabel.BEAT and reaction is PriceReaction.DOWN
        ) or (
            outcome is BeatLabel.MISS and reaction is PriceReaction.UP
        )
        return QuadrantResult(
            EarningsVersion.FULL, outcome.value, reaction, high_priority, False
        )

    def degraded(self, yoy_direction: Direction, price_change_pct: Value) -> QuadrantResult:
        reaction = self._reaction(price_change_pct)
        high_priority = (
            yoy_direction is Direction.IMPROVED and reaction is PriceReaction.DOWN
        ) or (
            yoy_direction is Direction.DECLINED and reaction is PriceReaction.UP
        )
        labels = {
            Direction.IMPROVED: "同比改善",
            Direction.FLAT: "同比持平",
            Direction.DECLINED: "同比下降",
        }
        return QuadrantResult(
            EarningsVersion.DEGRADED,
            labels[yoy_direction],
            reaction,
            high_priority,
            True,
        )

    def _reaction(self, price_change_pct: Value) -> PriceReaction:
        if price_change_pct.value is None:
            raise ValueError("price reaction requires an available value")
        if price_change_pct.value > self.flat_tolerance:
            return PriceReaction.UP
        if price_change_pct.value < -self.flat_tolerance:
            return PriceReaction.DOWN
        return PriceReaction.FLAT
