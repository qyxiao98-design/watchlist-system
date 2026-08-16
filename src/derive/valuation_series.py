"""Daily self-built valuation series with shares, PIT, and release-version guards."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Mapping

import pandas as pd

from src.core.value import Value


@dataclass(frozen=True, slots=True)
class ShareEvent:
    effective_date: date
    total_shares: Value
    event_type: str
    source_url: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.total_shares, Value):
            raise TypeError("total_shares must be a Value")
        if self.total_shares.value is None or self.total_shares.value <= 0:
            raise ValueError("share event requires positive total shares")


@dataclass(frozen=True, slots=True)
class FinancialRelease:
    report_period: date
    disclosure_date: date
    net_income_ttm: Value
    revenue_ttm: Value
    parent_equity: Value
    source_release: str
    is_revision: bool = False

    def __post_init__(self) -> None:
        for field in ("net_income_ttm", "revenue_ttm", "parent_equity"):
            if not isinstance(getattr(self, field), Value):
                raise TypeError(f"{field} must be a Value")
        if self.disclosure_date < self.report_period:
            raise ValueError("disclosure date cannot precede report period")
        if not self.source_release.strip():
            raise ValueError("source_release is required for append-only versioning")


def build_valuation_series(
    prices_raw: Mapping[date, Value],
    share_events: Iterable[ShareEvent],
    financial_releases: Iterable[FinancialRelease],
) -> pd.DataFrame:
    """Build only what was knowable on each day; unavailable inputs remain null."""

    events = sorted(share_events, key=lambda item: item.effective_date)
    releases = sorted(
        financial_releases,
        key=lambda item: (item.disclosure_date, item.report_period, item.source_release),
    )
    rows: list[dict[str, object]] = []
    for valuation_date, close in sorted(prices_raw.items()):
        if not isinstance(close, Value):
            raise TypeError("raw prices must be Value objects")
        share_event = _latest_share_event(events, valuation_date)
        release = _pit_release(releases, valuation_date)
        shares = share_event.total_shares.value if share_event else None
        market_cap = (
            close.value * shares
            if close.value is not None and shares is not None else None
        )
        net_income = release.net_income_ttm.value if release else None
        revenue = release.revenue_ttm.value if release else None
        equity = release.parent_equity.value if release else None
        rows.append({
            "date": pd.Timestamp(valuation_date),
            "close_raw": close.value,
            "share_effective_date": pd.Timestamp(share_event.effective_date) if share_event else pd.NaT,
            "total_shares": shares,
            "share_event_type": share_event.event_type if share_event else None,
            "financial_effective_date": pd.Timestamp(release.disclosure_date) if release else pd.NaT,
            "report_period": pd.Timestamp(release.report_period) if release else pd.NaT,
            "source_release": release.source_release if release else None,
            "is_revision": release.is_revision if release else None,
            "net_income_ttm": net_income,
            "revenue_ttm": revenue,
            "parent_equity": equity,
            "market_cap": market_cap,
            "pe_ttm": market_cap / net_income if market_cap is not None and net_income is not None and net_income > 0 else None,
            "pb": market_cap / equity if market_cap is not None and equity is not None and equity > 0 else None,
            "ps_ttm": market_cap / revenue if market_cap is not None and revenue is not None and revenue > 0 else None,
            "data_stale": bool(release and (valuation_date - release.report_period).days > 180),
            "version_policy": "version.source_release.v2",
        })
    return pd.DataFrame(rows)


def write_valuation_series(
    frame: pd.DataFrame,
    market: str,
    symbol: str,
    root: Path | str = Path("data/warehouse/valuation"),
) -> Path:
    target = Path(root) / market / f"{symbol}.parquet"
    target.parent.mkdir(parents=True, exist_ok=True)
    incoming = frame.copy()
    existing = pd.read_parquet(target) if target.exists() else pd.DataFrame()
    combined = pd.concat([existing, incoming], ignore_index=True)
    combined = combined.sort_values("date").drop_duplicates("date", keep="last")
    combined.to_parquet(target, index=False)
    return target


def historical_range_status(frame: pd.DataFrame, as_of: date) -> dict[str, object]:
    if frame.empty:
        return {"sample_years": 0.0, "status": "样本不足"}
    earliest = pd.Timestamp(frame["date"].min()).date()
    years = max(0.0, (as_of - earliest).days / 365.25)
    return {"sample_years": round(years, 2), "status": "充足" if years >= 5 else "样本不足"}


def _latest_share_event(events: list[ShareEvent], valuation_date: date) -> ShareEvent | None:
    eligible = [item for item in events if item.effective_date <= valuation_date]
    return eligible[-1] if eligible else None


def _pit_release(
    releases: list[FinancialRelease], valuation_date: date
) -> FinancialRelease | None:
    available = [item for item in releases if item.disclosure_date <= valuation_date]
    if not available:
        return None
    latest_period = max(item.report_period for item in available)
    period_versions = [item for item in available if item.report_period == latest_period]
    return max(period_versions, key=lambda item: (item.disclosure_date, item.source_release))
