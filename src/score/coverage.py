"""Transparent Part 3 score coverage denominators."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Iterable


@dataclass(frozen=True, slots=True)
class D12Coverage:
    stock_count: int
    scored_count: int
    pending_backfill: tuple[str, ...]
    negative_profit: tuple[str, ...]
    insufficient_history: tuple[str, ...]
    effective_denominator: int
    effective_scored: int
    effective_ratio_pct: float
    full_denominator: int
    full_scored: int
    full_ratio_pct: float

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def calculate_d12(
    *,
    stock_symbols: Iterable[str],
    scored_symbols: Iterable[str],
    pending_symbols: Iterable[str] = (),
    negative_profit_symbols: Iterable[str] = (),
    insufficient_history_symbols: Iterable[str] = (),
) -> D12Coverage:
    """Calculate effective and full D12 without hiding any exclusion."""

    stocks = set(stock_symbols)
    scored = set(scored_symbols) & stocks
    pending = set(pending_symbols) & stocks
    negative = set(negative_profit_symbols) & stocks
    insufficient = set(insufficient_history_symbols) & stocks

    # Mutually exclusive exclusion lists make the denominator auditable.
    negative -= pending
    insufficient -= pending | negative
    full_pool = stocks - negative - insufficient
    effective_pool = full_pool - pending
    effective_scored = scored & effective_pool
    full_scored = scored & full_pool

    def ratio(numerator: int, denominator: int) -> float:
        return round(numerator / denominator * 100, 2) if denominator else 0.0

    return D12Coverage(
        stock_count=len(stocks),
        scored_count=len(scored),
        pending_backfill=tuple(sorted(pending)),
        negative_profit=tuple(sorted(negative)),
        insufficient_history=tuple(sorted(insufficient)),
        effective_denominator=len(effective_pool),
        effective_scored=len(effective_scored),
        effective_ratio_pct=ratio(len(effective_scored), len(effective_pool)),
        full_denominator=len(full_pool),
        full_scored=len(full_scored),
        full_ratio_pct=ratio(len(full_scored), len(full_pool)),
    )
