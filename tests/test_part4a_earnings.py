from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from src.core.calendar import CalendarDateFact, CalendarDateType
from src.core.failure import FailureClass
from src.core.value import Tier, Value
from src.earnings.beat_engine import (
    BeatEngine,
    BeatLabel,
    EarningsVersion,
    MetricObservation,
)
from src.earnings.calendar import (
    EarningsTimeline,
    PreEarningsContext,
    PriorEarningsResult,
    TimelineStage,
)
from src.earnings.extractor import (
    AIDraftState,
    AIExtractionDraft,
    AIJudgmentBoundaryError,
    ExtractedFact,
    GuidanceDirection,
    GuidanceDraft,
    UntraceableNumberError,
)
from src.earnings.quadrant import Direction, EarningsQuadrant, PriceReaction
from src.gates.base import GateAction
from src.gates.gate4 import EarningsAssumptionGate
from src.score.engine import DisabledFactorError, FactorInput, ScoreEngine


NOW = datetime(2026, 8, 22, 12, 0, tzinfo=timezone.utc)
REPORT_PERIOD = date(2026, 6, 30)
DISCLOSURE_DATE = date(2026, 8, 20)


def value(
    number: float | None,
    *,
    as_of: date = REPORT_PERIOD,
    source: str = "sec_companyfacts",
    tier: Tier = Tier.T1,
    unit: str = "USD",
) -> Value:
    return Value(
        number, source, tier, as_of, NOW, "earnings.test.v1", unit=unit
    )


def consensus(number: float | None, *, as_of: date = date(2026, 8, 19)) -> Value:
    return value(
        number,
        as_of=as_of,
        source="finnhub_consensus",
        tier=Tier.T3,
    )


def price_change(number: float) -> Value:
    return value(number, as_of=date(2026, 8, 21), source="market_close", tier=Tier.T3, unit="percent")


def assessment(market: str = "US", with_baseline: bool = True):
    engine = BeatEngine()
    return engine.assess(
        ticker="ACME",
        market=market,
        report_period=REPORT_PERIOD,
        disclosure_date=DISCLOSURE_DATE,
        used_on=date(2026, 8, 21),
        observations={
            "revenue": MetricObservation(
                actual=value(110),
                consensus=consensus(100) if with_baseline else None,
                yoy_pct=value(12, unit="percent"),
                qoq_pct=value(3, unit="percent"),
            ),
            "profit": MetricObservation(
                actual=value(9),
                consensus=consensus(10) if with_baseline else None,
                yoy_pct=value(-5, unit="percent"),
                qoq_pct=value(1, unit="percent"),
            ),
        },
    )


def test_timeline_reads_existing_calendar_and_respects_three_windows():
    timeline = EarningsTimeline()
    actual = CalendarDateFact(
        DISCLOSURE_DATE,
        CalendarDateType.ACTUAL,
        "sec_edgar",
        Tier.T1,
        NOW,
        "calendar.actual.v1",
    )
    estimate = CalendarDateFact(
        DISCLOSURE_DATE,
        CalendarDateType.ESTIMATED,
        "issuer_ir",
        Tier.T2,
        NOW,
        "calendar.estimated.v1",
        rationale="issuer-announced date",
    )

    context = PreEarningsContext(
        consensus={"profit": consensus(1.2)},
        beat_history=(
            PriorEarningsResult(REPORT_PERIOD, "profit", BeatLabel.BEAT, value(3, unit="percent")),
        ),
        signal_score=value(68, unit="points"),
        previous_research_conclusion="Observe margin conversion.",
    )
    preparation = timeline.classify(
        "ACME", estimate, as_of=date(2026, 8, 13), preparation=context
    )
    assert preparation.stage is TimelineStage.PREPARE
    assert preparation.preparation is context
    assert timeline.classify("ACME", estimate, as_of=DISCLOSURE_DATE) is None
    assert timeline.classify("ACME", actual, as_of=DISCLOSURE_DATE).stage is TimelineStage.RELEASE_DAY
    assert timeline.classify("ACME", actual, as_of=date(2026, 8, 23)).stage is TimelineStage.POST_RELEASE
    assert timeline.classify("ACME", actual, as_of=date(2026, 8, 24)) is None


def test_full_market_uses_rule_engine_for_independent_revenue_and_profit_labels():
    result = assessment()

    assert result.version is EarningsVersion.FULL
    assert result.metrics["revenue"].label is BeatLabel.BEAT
    assert result.metrics["revenue"].surprise_pct.value == pytest.approx(10.0)
    assert result.metrics["profit"].label is BeatLabel.MISS
    assert result.metrics["profit"].surprise_pct.value == pytest.approx(-10.0)


@pytest.mark.parametrize("market", ["US", "HK"])
def test_no_baseline_forces_degraded_version_and_zero_beat_miss(market):
    result = assessment(market=market, with_baseline=False)

    assert result.version is EarningsVersion.DEGRADED
    assert all(item.label is None for item in result.metrics.values())
    assert all(item.surprise_pct is None for item in result.metrics.values())


def test_cn_is_always_degraded_even_if_a_consensus_value_is_supplied():
    result = assessment(market="CN", with_baseline=True)

    assert result.version is EarningsVersion.DEGRADED
    assert all(item.label is None for item in result.metrics.values())
    assert BeatEngine().factor_value(result).value is None


def test_hk_mixed_version_keeps_available_metric_and_degrades_missing_one():
    engine = BeatEngine()
    result = engine.assess(
        ticker="ACME.HK",
        market="HK",
        report_period=REPORT_PERIOD,
        disclosure_date=DISCLOSURE_DATE,
        used_on=DISCLOSURE_DATE,
        observations={
            "revenue": MetricObservation(value(110), consensus(100)),
            "profit": MetricObservation(value(9), None),
        },
    )

    assert result.version is EarningsVersion.DEGRADED
    assert result.metrics["revenue"].version is EarningsVersion.FULL
    assert result.metrics["revenue"].label is BeatLabel.BEAT
    assert result.metrics["profit"].version is EarningsVersion.DEGRADED
    assert result.metrics["profit"].label is None


def test_pit_blocks_early_use_and_post_disclosure_consensus():
    engine = BeatEngine()
    with pytest.raises(ValueError, match="before disclosure"):
        engine.assess(
            ticker="ACME",
            market="US",
            report_period=REPORT_PERIOD,
            disclosure_date=DISCLOSURE_DATE,
            used_on=DISCLOSURE_DATE - timedelta(days=1),
            observations={"profit": MetricObservation(value(1), consensus(1))},
        )
    with pytest.raises(ValueError, match="consensus snapshot postdates"):
        engine.assess(
            ticker="ACME",
            market="US",
            report_period=REPORT_PERIOD,
            disclosure_date=DISCLOSURE_DATE,
            used_on=DISCLOSURE_DATE,
            observations={
                "profit": MetricObservation(
                    value(1), consensus(1, as_of=DISCLOSURE_DATE + timedelta(days=1))
                )
            },
        )


def test_ai_extraction_accepts_only_exactly_traceable_numbers_and_stays_draft():
    source = "Revenue was $120 million and margin was 11.5%, versus 9.0% last year."
    draft = AIExtractionDraft.create(
        source_text=source,
        summary="Revenue was $120 million; margin was 11.5%.",
        facts={
            "revenue": ExtractedFact("revenue", "$120 million", value(120)),
            "margin": ExtractedFact("margin", "11.5%", value(11.5, unit="percent")),
        },
    )

    assert draft.ai_draft is True
    assert draft.number_traceable is True
    confirmed = draft.confirm("QY", NOW)
    assert confirmed.ai_draft is False
    assert confirmed.review.confirmed_by == "QY"


def test_ai_extraction_rejects_one_invented_number():
    with pytest.raises(UntraceableNumberError, match="12.5%"):
        AIExtractionDraft.create(
            source_text="Revenue grew 11.5%.",
            summary="Revenue grew 12.5%.",
            facts={},
        )


def test_ai_extraction_rejects_substring_number_and_wrong_normalized_value():
    with pytest.raises(UntraceableNumberError, match="12.5%"):
        AIExtractionDraft.create(
            source_text="Revenue grew 112.5%.",
            summary="Revenue grew 12.5%.",
            facts={},
        )
    with pytest.raises(UntraceableNumberError, match="revenue"):
        AIExtractionDraft.create(
            source_text="Revenue was $120 million.",
            summary="Revenue was $120 million.",
            facts={
                "revenue": ExtractedFact("revenue", "$120 million", value(999)),
            },
        )


def test_guidance_direction_remains_draft_until_human_confirmation():
    source = "Management raised full-year revenue guidance to $500 million."
    draft = GuidanceDraft(
        source_text=source,
        source_excerpt=source,
        proposed_direction=GuidanceDirection.UP,
        rationale="Revenue guidance is now $500 million.",
    )

    assert draft.direction_human_confirmed is False
    assert draft.confirm("QY", NOW).direction_human_confirmed is True


@pytest.mark.parametrize("phrase", ["业绩超预期", "results beat estimates", "profit miss"])
def test_ai_draft_cannot_make_beat_miss_judgment(phrase):
    with pytest.raises(AIJudgmentBoundaryError):
        AIExtractionDraft.create(source_text=phrase, summary=phrase, facts={})


def test_quadrant_highlights_full_diagonals_and_uses_safe_degraded_language():
    quadrant = EarningsQuadrant()

    beat_down = quadrant.full(BeatLabel.BEAT, price_change(-4))
    miss_up = quadrant.full(BeatLabel.MISS, price_change(3))
    degraded = quadrant.degraded(Direction.IMPROVED, price_change(-2))

    assert beat_down.high_priority and beat_down.price_reaction is PriceReaction.DOWN
    assert miss_up.high_priority and miss_up.price_reaction is PriceReaction.UP
    assert degraded.high_priority and degraded.approximate
    assert degraded.financial_axis == "同比改善"
    assert "预期" not in degraded.financial_axis


def valid_gate_record(**overrides):
    record = {
        "ticker": "ACME",
        "market": "US",
        "market_version": "完整",
        "baseline_available": True,
        "beat_label": "BEAT",
        "beat_determined_by": "RULE_ENGINE",
        "ai_generated": True,
        "ai_draft": True,
        "ai_number_traceable": True,
        "ai_confirmed_by": None,
        "disclosure_date": DISCLOSURE_DATE,
        "used_on": DISCLOSURE_DATE,
        "guidance_direction": None,
        "guidance_human_confirmed": False,
    }
    record.update(overrides)
    return record


def test_gate4_blocks_untraceable_ai_number_and_baselineless_beat(tmp_path):
    result = EarningsAssumptionGate(tmp_path).run([
        valid_gate_record(ai_number_traceable=False),
        valid_gate_record(baseline_available=False),
        valid_gate_record(market="CN", market_version="降级"),
    ], executed_at=NOW)
    checks = {item.name: item for item in result.checks}

    assert checks["earnings.number_traceable"].passed is False
    assert checks["earnings.no_baseline_no_beat"].passed is False
    assert result.action_taken is GateAction.BLOCK
    assert result.may_proceed is False


def test_gate4_guidance_is_degraded_until_human_confirmation(tmp_path):
    gate = EarningsAssumptionGate(tmp_path)
    result = gate.run([
        valid_gate_record(
            guidance_direction="UP",
            guidance_human_confirmed=False,
        )
    ], executed_at=NOW)
    checks = {item.name: item for item in result.checks}

    assert checks["earnings.guidance_human_confirmed"].passed is False
    assert checks["earnings.guidance_human_confirmed"].failure_class is FailureClass.NOT_TESTED
    assert result.action_taken is GateAction.DEGRADE
    assert result.awaiting_human is True
    confirmed = gate.confirm(
        result.report_id,
        confirmed_by="QY",
        confirmed_at=NOW + timedelta(minutes=1),
    )
    assert confirmed.may_proceed is True


def expectation_factor(raw: float, market: str, *, market_version: str = "完整") -> FactorInput:
    raw_value = value(raw, as_of=DISCLOSURE_DATE, source="derived:earnings-rule-engine", tier=Tier.T3, unit="percent")
    null = value(None, as_of=DISCLOSURE_DATE, source="derived:earnings-rule-engine", tier=Tier.T3, unit="percentile")
    return FactorInput(
        factor_id="earnings.expectation_gap.v1",
        category="expectation_gap",
        raw_value=raw_value,
        percentile=null,
        percentile_type=None,
        ranking_pool=None,
        sample_size=None,
        market_version=market_version,
    )


def test_cn_expectation_gap_is_rejected_from_signal_score():
    with pytest.raises(DisabledFactorError, match="not score-eligible"):
        ScoreEngine().score(
            symbol="600000.SH",
            market="CN",
            template_id="T1",
            factors=[expectation_factor(5, "CN")],
            as_of=DISCLOSURE_DATE,
        )


def test_degraded_expectation_gap_cannot_bypass_score_entrypoint():
    with pytest.raises(DisabledFactorError, match="market_version=完整"):
        ScoreEngine().score(
            symbol="ACME",
            market="US",
            template_id="T1",
            factors=[expectation_factor(5, "US", market_version="降级")],
            as_of=DISCLOSURE_DATE,
        )


def test_only_configured_templates_and_markets_have_expectation_weight():
    expected = {
        "T1_半导体与电子硬件.yaml": {"US": 0.25, "HK": 0.10},
        "T2_生物科技与制药.yaml": {"US": 0.20, "HK": 0.10},
        "T7_互联网与软件.yaml": {"US": 0.25, "HK": 0.15},
        "T10_消费与零售.yaml": {"US": 0.15, "HK": 0.15},
    }
    for path in Path("config/factors").glob("T*.yaml"):
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        for market, weights in config["market_weights"].items():
            actual = weights.get("expectation_gap", 0)
            assert actual == expected.get(path.name, {}).get(market, 0)
            if market == "CN":
                assert actual == 0


def test_us_expectation_gap_uses_threshold_band_without_ai():
    ledger = ScoreEngine().score(
        symbol="NVDA",
        market="US",
        template_id="T1",
        factors=[expectation_factor(6, "US")],
        as_of=DISCLOSURE_DATE,
    )

    row = next(item for item in ledger.rows if item.factor_id == "earnings.expectation_gap.v1")
    assert row.scoring_method == "阈值"
    assert row.factor_score.value == 75
    assert row.raw_value.source == "derived:earnings-rule-engine"
