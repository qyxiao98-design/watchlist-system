from datetime import date, datetime, timezone

import pytest

from src.core.value import Tier, Value
from src.gates.gate3 import ScoringGate
from src.score.engine import DisabledFactorError, FactorInput, P1Context, ScoreEngine


AS_OF = date(2026, 8, 14)
FETCHED = datetime(2026, 8, 15, tzinfo=timezone.utc)


def value(number, method="fixture.raw.v1"):
    return Value(number, "fixture", Tier.T2, AS_OF, FETCHED, method, unit="ratio")


def factor(factor_id, category, percentile, *, pool="L3:US:T1", n=30):
    return FactorInput(
        factor_id,
        category,
        value(12.0),
        value(percentile, "score.factor_cross_section.v1"),
        "CROSS_SECTION",
        pool,
        n,
    )


def test_cycle_template_rejects_pe_factor():
    with pytest.raises(DisabledFactorError):
        ScoreEngine().score(
            symbol="CF",
            market="US",
            template_id="T3",
            factors=(factor("valuation.pe_percentile.v1", "valuation", 0.2),),
            as_of=AS_OF,
        )


def test_weight_redistribution_balances_ledger_and_preserves_drilldown():
    ledger = ScoreEngine().score(
        symbol="NVDA",
        market="US",
        template_id="T1",
        factors=(
            factor("valuation.pb_percentile.v1", "valuation", 0.2),
            factor("quality.fcf_conversion.v1", "quality", 0.8),
            factor("technical.residual_momentum.v1", "technical", 0.7),
        ),
        as_of=AS_OF,
    )
    assert ledger.ledger_balances
    assert abs(sum({row.category: row.effective_category_weight for row in ledger.rows}.values()) - 1) < 0.001
    assert ledger.redistribution_notes
    assert all(row.drill_down_intact for row in ledger.rows)


def test_p1_forces_avoid_but_keeps_numeric_score():
    ledger = ScoreEngine().score(
        symbol="TEST",
        market="US",
        template_id="T9",
        factors=(
            factor("risk.cash_runway_months.v1", "cash_safety", 0.9, pool="L3:US:T9", n=31),
            factor("technical.relative_strength_30d.v1", "technical", 0.9, pool="L3:US:T9", n=31),
        ),
        as_of=AS_OF,
        p1=P1Context(cash_runway_months=value(6)),
    )
    assert ledger.rating == "Avoid"
    assert ledger.final_score.value is not None
    assert "cash_runway" in ledger.p1_triggers


def test_core_completeness_caps_technical_only_result():
    ledger = ScoreEngine().score(
        symbol="NVDA",
        market="US",
        template_id="T1",
        factors=(factor("technical.residual_momentum.v1", "technical", 0.99),),
        as_of=AS_OF,
    )
    assert ledger.rating == "Neutral"
    assert ledger.core_completeness == 0


def test_gate3_passes_balanced_auditable_ledger(tmp_path):
    ledger = ScoreEngine().score(
        symbol="NVDA",
        market="US",
        template_id="T1",
        factors=(
            factor("valuation.pb_percentile.v1", "valuation", 0.2),
            factor("quality.fcf_conversion.v1", "quality", 0.8),
            factor("technical.residual_momentum.v1", "technical", 0.7),
        ),
        as_of=AS_OF,
    )
    result = ScoringGate(tmp_path).run((ledger,), executed_at=FETCHED)
    assert result.checks_passed
    assert result.may_proceed
