"""Versioned Part 3 method registry used by GATE-2."""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True, slots=True)
class MethodSpec:
    method_id: str
    input_fields: tuple[str, ...]
    pit_required: bool = True
    percentile_type: str | None = None
    ranking_pool_required: bool = False
    negative_handling: str | None = None

    def to_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["input_fields"] = list(self.input_fields)
        return payload


METHOD_SPECS = (
    MethodSpec("valuation.pe_percentile.v1", ("pe_ttm",), percentile_type="TIME_SERIES", negative_handling="EXCLUDE_NEGATIVE"),
    MethodSpec("valuation.pb_percentile.v1", ("pb",), percentile_type="TIME_SERIES", negative_handling="EXCLUDE_NEGATIVE"),
    MethodSpec("valuation.ps_percentile.v1", ("ps_ttm",), percentile_type="TIME_SERIES", negative_handling="EXCLUDE_NEGATIVE"),
    MethodSpec("valuation.ev_ebitda.v1", ("enterprise_value", "ebitda")),
    MethodSpec("valuation.industry_median_pe.v1", ("peer_pe_ttm",), ranking_pool_required=True, negative_handling="EXCLUDE_NONPOSITIVE"),
    MethodSpec("valuation.ah_premium.v1", ("a_price", "fx_a_to_h", "h_price")),
    MethodSpec("quality.roe_ttm.v2", ("net_income_ttm", "average_parent_equity")),
    MethodSpec("quality.roic.v1", ("nopat", "invested_capital")),
    MethodSpec("quality.gross_margin_trend.v1", ("gross_margin_quarterly",)),
    MethodSpec("quality.accrual_ratio.v1", ("net_income", "operating_cash_flow", "total_assets")),
    MethodSpec("quality.shareholder_yield.v1", ("dividends", "net_buybacks", "market_cap")),
    MethodSpec("quality.fcf_conversion.v1", ("free_cash_flow", "net_income")),
    MethodSpec("technical.momentum_12_1.v1", ("close_qfq",)),
    MethodSpec("technical.residual_momentum.v1", ("asset_return_qfq", "benchmark_return_qfq")),
    MethodSpec("technical.relative_strength_30d.v1", ("asset_close_qfq", "benchmark_close_qfq")),
    MethodSpec("technical.dist_52w_high.v1", ("close_qfq",)),
    MethodSpec("technical.crowding.v1", ("factor_return", "return_contribution_share")),
    MethodSpec("flow.turnover_20d.v1", ("daily_turnover",)),
    MethodSpec("flow.northbound_20d.v1", ("northbound_net_flow",)),
    MethodSpec("flow.margin_balance_change.v1", ("margin_balance_start", "margin_balance_end")),
    MethodSpec("risk.net_debt_ebitda.v1", ("net_debt", "ebitda")),
    MethodSpec("risk.dilution_12m.v1", ("shares_start", "shares_end")),
    MethodSpec("risk.liquidity_floor.v1", ("turnover_20d",)),
    MethodSpec("risk.cash_runway_months.v1", ("cash", "average_quarterly_operating_outflow")),
    MethodSpec("risk.audit_flag.v1", ("audit_or_regulatory_flag",)),
    MethodSpec("risk.lockup_expiry.v1", ("days_to_lockup_expiry",)),
    MethodSpec(
        "score.factor_cross_section.v1",
        ("factor_raw_value", "same_market_same_template_pool"),
        percentile_type="CROSS_SECTION",
        ranking_pool_required=True,
        negative_handling="FACTOR_SPECIFIC",
    ),
    MethodSpec(
        "score.factor_time_series_percentile.v1",
        ("factor_raw_value", "own_pit_history"),
        percentile_type="TIME_SERIES",
        negative_handling="FACTOR_SPECIFIC",
    ),
    MethodSpec("score.factor_threshold_band.v1", ("factor_raw_value", "configured_threshold_bands")),
    MethodSpec(
        "score.factor_cross_section_reference.v1",
        ("factor_raw_value", "same_market_same_template_pool"),
        percentile_type="CROSS_SECTION",
        ranking_pool_required=True,
        negative_handling="FACTOR_SPECIFIC",
    ),
    MethodSpec("score.weighted_contribution.v1", ("factor_score", "factor_weight", "category_weight")),
    MethodSpec("score.weighted_total.v1", ("weighted_contributions",)),
    MethodSpec("score.risk_deduction.v1", ("risk_factor_scores",)),
    MethodSpec("score.final.v1", ("weighted_total", "risk_deduction")),
    MethodSpec("score.reference_only.v1", ("asset_type",)),
)


def method_spec_records() -> list[dict[str, object]]:
    return [item.to_dict() for item in METHOD_SPECS]
