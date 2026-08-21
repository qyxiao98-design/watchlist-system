from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from src.core.value import Tier, Value
from src.derive.base import InputFact
from src.derive.indicators import (
    accrual_ratio,
    ah_premium,
    cash_runway_months,
    distance_to_52w_high,
    momentum_12_1,
)
from src.derive.methods import method_spec_records
from src.derive.percentile import (
    PercentileType,
    RankingObservation,
    cross_sectional_percentile,
    time_series_percentile,
)
from src.gates.base import GateAction
from src.gates.gate2 import MethodologyGate


AS_OF = date(2026, 8, 14)
FETCHED = datetime(2026, 8, 15, tzinfo=timezone.utc)


def value(number, day=AS_OF, method="input.test.v1"):
    return Value(number, "synthetic", Tier.T3, day, FETCHED, method, unit="test")


def fact(name, number, day=AS_OF):
    return InputFact(name, value(number, day))


def test_time_series_percentile_is_pit_safe_and_excludes_negative_values():
    history = [value(float(i), AS_OF - timedelta(days=250 - i)) for i in range(250)]
    history += [value(-2, AS_OF - timedelta(days=2)), value(999, AS_OF + timedelta(days=1))]
    result = time_series_percentile(
        value(125),
        history,
        as_of=AS_OF,
        method_id="valuation.pe_percentile.v1",
        window_years=5,
    )
    assert result.percentile_type is PercentileType.TIME_SERIES
    assert result.sample_size == 250
    assert result.excluded_negative == 1
    assert result.metric.value.value == pytest.approx(0.502)
    assert all(item.value.as_of <= AS_OF for item in result.metric.inputs)


def test_time_series_percentile_returns_null_below_250_observations():
    history = [value(float(i), AS_OF - timedelta(days=249 - i)) for i in range(249)]
    result = time_series_percentile(
        value(125), history, as_of=AS_OF,
        method_id="valuation.pe_percentile.v1", window_years=5,
    )
    assert result.metric.value.value is None
    assert result.annotation == "历史不足(N=249)"


def test_cross_section_requires_same_market_template_and_minimum_sample():
    target = RankingObservation("A", "US", "T1", "Semis", "pe", value(20))
    rows = [
        RankingObservation(str(i), "US", "T1", "Semis", "pe", value(float(i)))
        for i in range(1, 30)
    ]
    unavailable = cross_sectional_percentile(
        target,
        rows,
        as_of=AS_OF,
        pool_name="us_watchlist_same_template",
        method_id="score.factor_cross_section.v1",
        normal_minimum=100,
        caution_minimum=30,
        caution_label="small(N={sample_size})",
    )
    assert unavailable.sample_size == 29
    assert unavailable.metric.value.value is None
    rows.append(RankingObservation("30", "US", "T1", "Semis", "pe", value(30)))
    caution = cross_sectional_percentile(
        target,
        rows,
        as_of=AS_OF,
        pool_name="us_watchlist_same_template",
        method_id="score.factor_cross_section.v1",
        normal_minimum=100,
        caution_minimum=30,
        caution_label="small(N={sample_size})",
    )
    assert caution.metric.value.value is not None
    assert caution.annotation == "small(N=30)"


def test_cross_section_rejects_future_pool_input():
    target = RankingObservation("A", "US", "T1", "Semis", "pe", value(20))
    future = RankingObservation(
        "B", "US", "T1", "Semis", "pe",
        value(10, AS_OF + timedelta(days=1)),
    )
    with pytest.raises(ValueError, match="future"):
        cross_sectional_percentile(
            target,
            [future],
            as_of=AS_OF,
            pool_name="test",
            method_id="score.factor_cross_section.v1",
            normal_minimum=1,
            caution_minimum=1,
            caution_label="small(N={sample_size})",
        )


def test_ah_premium_requires_same_day_prices_and_fx():
    valid = ah_premium(fact("a", 10), fact("fx", 1.1), fact("h", 5), as_of=AS_OF)
    stale = ah_premium(
        fact("a", 10),
        fact("fx", 1.1, AS_OF - timedelta(days=1)),
        fact("h", 5),
        as_of=AS_OF,
    )
    assert valid.value.value == pytest.approx(1.2)
    assert stale.value.value is None
    assert stale.metadata["same_day"] is False


def test_indicator_outputs_keep_method_and_drill_down_inputs():
    metric = accrual_ratio(fact("income", 10), fact("ocf", 8), fact("assets", 100), as_of=AS_OF)
    assert metric.value.value == pytest.approx(0.02)
    assert metric.value.method == "quality.accrual_ratio.v1"
    assert [item.field for item in metric.inputs] == ["income", "ocf", "assets"]
    assert cash_runway_months(fact("cash", 120), fact("burn", 30), as_of=AS_OF).value.value == 12


def test_technical_methods_declare_adjusted_series_and_do_not_use_future_values():
    prices = [
        InputFact(f"close_qfq[{i}]", value(100 + i, AS_OF - timedelta(days=260 - i)))
        for i in range(261)
    ]
    momentum = momentum_12_1(prices, as_of=AS_OF)
    high = distance_to_52w_high(prices, as_of=AS_OF)
    assert momentum.metadata["adjustment"] == "qfq"
    assert high.metadata["adjustment"] == "qfq"
    future = prices + [InputFact("future", value(500, AS_OF + timedelta(days=1)))]
    with pytest.raises(ValueError, match="future"):
        distance_to_52w_high(future, as_of=AS_OF)


def test_gate2_passes_method_registry_but_waits_for_real_human(tmp_path):
    result = MethodologyGate(tmp_path).run(
        method_spec_records(),
        executed_at=FETCHED,
    )
    assert result.checks_passed
    assert result.awaiting_human
    assert result.action_taken is GateAction.BLOCK
    assert not result.may_proceed


def test_every_factor_declares_scoring_method_and_every_threshold_band_has_basis():
    config = yaml.safe_load(Path("config/factors/_base.yaml").read_text(encoding="utf-8"))
    factors = config["factors"]
    assert factors
    assert all(
        spec.get("scoring_method") in {"time_series_percentile", "threshold_band"}
        for spec in factors.values()
    )
    for spec in factors.values():
        if spec["scoring_method"] != "threshold_band":
            continue
        source = factors[spec["threshold_alias"]] if spec.get("threshold_alias") else spec
        groups = list(source.get("bands_by_market", {}).values()) or [source.get("bands", [])]
        assert all(groups)
        assert all(band.get("basis") and "score" in band for bands in groups for band in bands)
