from datetime import date, datetime, timezone
from pathlib import Path

from src.core.value import Tier, Value
from src.derive.valuation_series import FinancialRelease, ShareEvent, build_valuation_series
from src.gates.base import GateAction
from src.gates.gate1 import FactGate


def val(number, as_of, method="financial.input.v1", tier=Tier.T1, currency="CNY"):
    return Value(
        number, "official", tier, as_of,
        datetime(2026, 8, 15, tzinfo=timezone.utc), method, currency=currency,
    )


def release(period, disclosed, income, revenue=1000, equity=500, name="original", revision=False):
    return FinancialRelease(
        period, disclosed, val(income, period), val(revenue, period), val(equity, period),
        name, revision,
    )


def test_pit_uses_previous_release_before_new_disclosure():
    prices = {
        date(2026, 4, 29): val(10, date(2026, 4, 29), "market.close.v1"),
        date(2026, 4, 30): val(10, date(2026, 4, 30), "market.close.v1"),
    }
    shares = [ShareEvent(date(2025, 1, 1), val(100, date(2025, 1, 1)), "baseline")]
    releases = [
        release(date(2025, 12, 31), date(2026, 3, 1), 50),
        release(date(2026, 3, 31), date(2026, 4, 30), 80),
    ]
    frame = build_valuation_series(prices, shares, releases)
    assert list(frame["net_income_ttm"]) == [50, 80]


def test_no_latest_share_backfill_before_first_event():
    prices = {date(2024, 1, 1): val(10, date(2024, 1, 1), "market.close.v1")}
    shares = [ShareEvent(date(2024, 6, 6), val(140, date(2024, 6, 6)), "bonus_issue")]
    frame = build_valuation_series(prices, shares, [])
    assert frame.iloc[0]["total_shares"] is None
    assert frame.iloc[0]["market_cap"] is None


def test_nonpositive_denominators_produce_null_not_sentinel():
    prices = {date(2026, 5, 1): val(10, date(2026, 5, 1), "market.close.v1")}
    shares = [ShareEvent(date(2020, 1, 1), val(100, date(2020, 1, 1)), "baseline")]
    releases = [release(date(2026, 3, 31), date(2026, 4, 30), -1, revenue=0, equity=-2)]
    row = build_valuation_series(prices, shares, releases).iloc[0]
    assert row["pe_ttm"] is None or row["pe_ttm"] != row["pe_ttm"]
    assert row["pb"] is None or row["pb"] != row["pb"]
    assert row["ps_ttm"] is None or row["ps_ttm"] != row["ps_ttm"]


def test_revision_does_not_rewrite_days_before_revision_disclosure():
    prices = {
        date(2026, 4, 1): val(10, date(2026, 4, 1), "market.close.v1"),
        date(2026, 5, 1): val(10, date(2026, 5, 1), "market.close.v1"),
    }
    shares = [ShareEvent(date(2020, 1, 1), val(100, date(2020, 1, 1)), "baseline")]
    releases = [
        release(date(2025, 12, 31), date(2026, 3, 1), 50, name="v1"),
        release(date(2025, 12, 31), date(2026, 4, 15), 40, name="v2", revision=True),
    ]
    frame = build_valuation_series(prices, shares, releases)
    assert list(frame["net_income_ttm"]) == [50, 40]
    assert list(frame["source_release"]) == ["v1", "v2"]


def test_gate1_block_rule_overrides_degrade_and_flag(tmp_path):
    item = {
        "symbol": "AAPL", "market": "US", "facts": {"price": 12.0},
        "stale_substitution": True,
    }
    coverage = {key: (1, 1) for key in (
        "current_price", "daily_bars", "financial_statements", "disclosure_dates", "valuation"
    )}
    result = FactGate(report_root=tmp_path / "gates").run(
        [item], coverage=coverage,
        executed_at=datetime(2026, 8, 15, tzinfo=timezone.utc),
    )
    assert result.action_taken is GateAction.BLOCK
    assert not result.may_proceed


def test_gate1_flag_allows_automatic_flow(tmp_path):
    fact = val(0.31, date(2026, 8, 15), "market.return.v1", currency="USD")
    item = {"symbol": "AAPL", "market": "US", "facts": {"daily_return": fact}}
    coverage = {key: (1, 1) for key in (
        "current_price", "daily_bars", "financial_statements", "disclosure_dates", "valuation"
    )}
    result = FactGate(report_root=tmp_path / "gates").run(
        [item], coverage=coverage,
        executed_at=datetime(2026, 8, 15, tzinfo=timezone.utc),
    )
    assert result.action_taken is GateAction.FLAG
    assert result.may_proceed
