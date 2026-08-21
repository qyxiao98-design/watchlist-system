from datetime import date, datetime, timezone

import pytest

from src.core.value import Tier, Value
from src.gates.gate3 import ScoringGate
from src.score.engine import DisabledFactorError, FactorInput, P1Context, ScoreEngine


AS_OF = date(2026, 8, 14)
FETCHED = datetime(2026, 8, 15, tzinfo=timezone.utc)


def value(number, method="fixture.raw.v1"):
    return Value(number, "fixture", Tier.T2, AS_OF, FETCHED, method, unit="ratio")


def factor(
    factor_id, category, percentile, *, pool="SELF:US:T1", n=250, raw=12.0,
    reference=None, reference_n=None,
):
    return FactorInput(
        factor_id,
        category,
        value(raw),
        value(percentile, "score.factor_time_series_percentile.v1"),
        "TIME_SERIES",
        pool,
        n,
        reference_percentile=(
            value(reference, "score.factor_cross_section_reference.v1")
            if reference is not None else None
        ),
        reference_pool="L3:US:T1" if reference is not None else None,
        reference_sample_size=reference_n,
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


def test_ledger_markdown_displays_factor_source_tier():
    ledger = ScoreEngine().score(
        symbol="NVDA", market="US", template_id="T1",
        factors=(factor("quality.fcf_conversion.v1", "quality", 0.8),),
        as_of=AS_OF,
    )

    markdown = ledger.to_markdown()

    assert "| Source | Tier |" in markdown
    assert "| fixture | T2 |" in markdown


def test_p1_forces_avoid_but_keeps_numeric_score():
    ledger = ScoreEngine().score(
        symbol="TEST",
        market="US",
        template_id="T9",
        factors=(
            factor("risk.cash_runway_months.v1", "cash_safety", None, raw=6),
            factor("technical.relative_strength_30d.v1", "technical", 0.9),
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


def test_threshold_band_is_config_driven_and_time_series_history_is_enforced():
    threshold = ScoreEngine().score(
        symbol="TEST", market="US", template_id="T3",
        factors=(factor("risk.net_debt_ebitda.v1", "risk", None, raw=1.5),),
        as_of=AS_OF,
    )
    assert threshold.rows[0].scoring_method == "阈值"
    assert threshold.rows[0].factor_score.value == 80

    short = ScoreEngine().score(
        symbol="NVDA", market="US", template_id="T1",
        factors=(factor("valuation.pb_percentile.v1", "valuation", 0.2, n=249),),
        as_of=AS_OF,
    )
    assert short.final_score.value is None
    assert short.rows[0].status == "UNAVAILABLE"
    assert "历史不足(N=249)" in short.rows[0].note


def test_cross_section_reference_n29_hidden_n30_displayed_and_never_contributes():
    engine = ScoreEngine()
    hidden = engine.score(
        symbol="NVDA", market="US", template_id="T1",
        factors=(factor("valuation.pb_percentile.v1", "valuation", 0.2, reference=0.8, reference_n=29),),
        as_of=AS_OF,
    )
    assert all(row.scoring_method != "横截面(参考)" for row in hidden.rows)

    displayed = engine.score(
        symbol="NVDA", market="US", template_id="T1",
        factors=(factor("valuation.pb_percentile.v1", "valuation", 0.2, reference=0.8, reference_n=30),),
        as_of=AS_OF,
    )
    reference = next(row for row in displayed.rows if row.scoring_method == "横截面(参考)")
    assert reference.status == "REFERENCE_ONLY"
    assert reference.factor_weight == 0
    assert reference.contribution.value is None
    assert displayed.raw_score.value == hidden.raw_score.value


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
