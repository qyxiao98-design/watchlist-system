from datetime import date, datetime, timezone
from pathlib import Path

import pytest
import yaml

from src.core.failure import FailureClass
from src.core.value import Tier, Value
from src.ingest.adapters.base import Adapter, SourceError
from src.ingest.adapters.market import enforce_yahoo_boundary
from src.ingest.router import Router


POLICY = {
    "concurrency": 1, "min_interval_seconds": 0, "jitter_seconds": [0, 0],
    "max_retries": 0, "backoff": "exponential",
}


class FakeAdapter(Adapter):
    def __init__(self, source, tier, values=None, failure=FailureClass.DATA_UNAVAILABLE, threshold=100):
        super().__init__(
            source, tier, POLICY, blocked_threshold=threshold,
            sleeper=lambda _: None, clock=lambda: 1.0, random_uniform=lambda *_: 0,
        )
        self.values = values or {}
        self.failure = failure

    def fetch_one(self, symbol, field, **kwargs):
        if symbol not in self.values:
            raise SourceError("not available", self.failure)
        return self.values[symbol]


def fact(source, tier, number=1):
    return Value(
        number, source, tier, date(2026, 8, 15),
        datetime(2026, 8, 15, tzinfo=timezone.utc), "test.v1",
    )


def router_config(path: Path):
    payload = {
        "policies": {"prefer_highest_tier": True},
        "routes": {
            "us_current_price": {
                "primary": {"source": "t3", "tier": "T3"},
                "fallback": [{"source": "t1", "tier": "T1"}, {"source": "t2", "tier": "T2"}],
            }
        },
        "blocked_sources": {},
    }
    path.write_text(yaml.safe_dump(payload), encoding="utf-8")


def test_router_uses_highest_tier_even_if_configuration_is_out_of_order(tmp_path):
    config = tmp_path / "sources.yaml"
    router_config(config)
    router = Router({
        "t1": FakeAdapter("t1", Tier.T1, {"AAPL": fact("t1", Tier.T1)}),
        "t2": FakeAdapter("t2", Tier.T2, {"AAPL": fact("t2", Tier.T2)}),
        "t3": FakeAdapter("t3", Tier.T3, {"AAPL": fact("t3", Tier.T3)}),
    }, config)
    result = router.fetch("US", "current_price", ["AAPL"])
    assert result["AAPL"].source == "t1"
    assert router.adapters["t2"].requests_attempted == 0


def test_router_falls_back_only_for_unresolved_symbols(tmp_path):
    config = tmp_path / "sources.yaml"
    router_config(config)
    router = Router({
        "t1": FakeAdapter("t1", Tier.T1, {"AAPL": fact("t1", Tier.T1)}),
        "t2": FakeAdapter("t2", Tier.T2, {"MSFT": fact("t2", Tier.T2)}),
        "t3": FakeAdapter("t3", Tier.T3),
    }, config)
    result = router.fetch("US", "current_price", ["AAPL", "MSFT", "VOID"])
    assert result["AAPL"].source == "t1"
    assert result["MSFT"].source == "t2"
    assert result["VOID"] is None and "VOID" in router.last_pending


def test_more_than_100_requests_with_zero_success_becomes_blocked():
    adapter = FakeAdapter("dead", Tier.T3, threshold=100)
    result = adapter.fetch([f"S{i}" for i in range(105)], "current_price")
    assert all(value is None for value in result.values())
    assert adapter.requests_attempted == 101
    assert adapter.circuit_failure is FailureClass.BLOCKED
    assert adapter.failures["S104"] is FailureClass.BLOCKED


def test_rate_limit_is_not_misclassified_as_unavailable():
    adapter = FakeAdapter("limited", Tier.T3, failure=FailureClass.RATE_LIMITED)
    assert adapter.fetch(["AAPL"], "current_price")["AAPL"] is None
    assert adapter.failures["AAPL"] is FailureClass.RATE_LIMITED


def test_yahoo_quote_summary_is_permanently_rejected():
    with pytest.raises(SourceError) as exc:
        enforce_yahoo_boundary("https://query1.finance.yahoo.com/v10/finance/quoteSummary/AAPL")
    assert exc.value.failure_class is FailureClass.BLOCKED


def test_same_source_concurrency_must_be_one():
    bad_policy = {**POLICY, "concurrency": 2}
    with pytest.raises(ValueError):
        Adapter("x", Tier.T3, bad_policy)
