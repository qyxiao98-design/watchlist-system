from datetime import date, datetime, timezone

from src.core.value import Tier, Value
from src.score.router import RoutingFacts, TemplateRouter


def value(number):
    return Value(
        number,
        "official",
        Tier.T1,
        date(2026, 6, 30),
        datetime(2026, 8, 16, tzinfo=timezone.utc),
        "profit.parent_quarter.v1",
    )


def test_preprofit_financial_fact_overrides_digital_and_manual_classification():
    result = TemplateRouter().route(
        RoutingFacts(
            "COIN",
            "US",
            "STOCK",
            quarterly_net_income=(value(-1), value(-2), value(-3), value(-4)),
            is_biotech=False,
            industry_code="financials",
        )
    )
    assert result.template_id == "T9"
    assert result.stage == "STEP_1_PREPROFIT"
    assert not result.manual_override_applied


def test_preprofit_biotech_routes_to_t2a():
    result = TemplateRouter().route(
        RoutingFacts(
            "MRNA",
            "US",
            "STOCK",
            quarterly_net_income=(value(-1), value(-2), value(-3), value(-4)),
            is_biotech=True,
        )
    )
    assert result.template_id == "T2A"


def test_digital_asset_precedes_industry_and_manual_override():
    result = TemplateRouter().route(
        RoutingFacts("MSTR", "US", "STOCK", industry_code="internet_software")
    )
    assert result.template_id == "T8"
    assert result.stage == "STEP_2_DIGITAL_ASSET"


def test_manual_override_applies_only_after_financial_and_digital_rules():
    result = TemplateRouter().route(
        RoutingFacts("603993.SH", "CN", "STOCK", industry_code="financials")
    )
    assert result.template_id == "T3"
    assert result.stage == "STEP_4_MANUAL_OVERRIDE"
    assert result.manual_override_applied
    assert result.reason


def test_xingyun_technology_uses_current_business_route():
    result = TemplateRouter().route(
        RoutingFacts("300209.SZ", "CN", "STOCK")
    )
    assert result.template_id == "T7"
    assert result.stage == "STEP_4_MANUAL_OVERRIDE"
    assert result.manual_override_applied


def test_non_equity_assets_are_explicit_reference_inputs():
    result = TemplateRouter().route(RoutingFacts("LC.GFE", "FUTURE", "FUTURES"))
    assert result.routed
    assert not result.scoring_eligible
    assert result.template_id is None
