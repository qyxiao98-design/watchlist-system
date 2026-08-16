"""Configuration-driven scoring engine; it never invents missing factor values."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterable, Mapping

import yaml

from src.core.value import Tier, Value
from src.score.ledger import FactorLedgerRow, ScoreLedger


@dataclass(frozen=True, slots=True)
class FactorInput:
    factor_id: str
    category: str
    raw_value: Value
    percentile: Value
    percentile_type: str | None
    ranking_pool: str | None
    sample_size: int | None
    note: str = ""


@dataclass(frozen=True, slots=True)
class P1Context:
    accrual_ratio: Value | None = None
    net_income: Value | None = None
    operating_cash_flow: Value | None = None
    cash_runway_months: Value | None = None
    dilution_12m: Value | None = None
    audit_or_regulatory_flag: bool = False
    turnover_20d: Value | None = None
    mnav: Value | None = None
    sustained_issuance: bool = False
    convertible_maturity_months: Value | None = None
    refinancing_arranged: bool = False
    crypto_return_30d: Value | None = None


class DisabledFactorError(ValueError):
    pass


class ScoreEngine:
    def __init__(
        self,
        *,
        factor_root: Path | str = Path("config/factors"),
        scoring_path: Path | str = Path("config/scoring.yaml"),
    ) -> None:
        self.factor_root = Path(factor_root)
        self.scoring = yaml.safe_load(Path(scoring_path).read_text(encoding="utf-8"))
        self.base = yaml.safe_load((self.factor_root / "_base.yaml").read_text(encoding="utf-8"))

    def score(
        self,
        *,
        symbol: str,
        market: str,
        template_id: str,
        factors: Iterable[FactorInput],
        as_of: date,
        p1: P1Context | None = None,
    ) -> ScoreLedger:
        template = self._template(template_id)
        factor_rows = tuple(factors)
        disabled = _disabled(template, template_id)
        called_disabled = sorted({row.factor_id for row in factor_rows} & set(disabled))
        if called_disabled:
            reasons = "; ".join(f"{item}: {disabled[item]}" for item in called_disabled)
            raise DisabledFactorError(f"disabled factor called for {template_id}: {reasons}")

        weights = _market_weights(template, template_id, market)
        minimum_coverage = float(self.scoring["category_coverage"]["minimum_for_weight"])
        grouped = {category: [row for row in factor_rows if row.category == category] for category in weights}
        coverage = {
            category: (
                sum(row.percentile.value is not None for row in rows) / len(rows) if rows else 0.0
            )
            for category, rows in grouped.items()
        }
        eligible = [category for category in weights if coverage[category] >= minimum_coverage]
        effective_weights, notes = _redistribute(weights, eligible, coverage)

        rows: list[FactorLedgerRow] = []
        now = datetime.now(timezone.utc)
        for category, inputs in grouped.items():
            available = [item for item in inputs if item.percentile.value is not None]
            factor_weight = 1.0 / len(available) if available else 0.0
            for item in inputs:
                catalog = self.base["factors"].get(item.factor_id)
                if catalog is None:
                    raise KeyError(f"factor {item.factor_id} is absent from the versioned catalog")
                if item.raw_value.as_of > as_of or item.percentile.as_of > as_of:
                    raise ValueError(f"future input detected for {item.factor_id}")
                score_number = _directional_score(
                    item.percentile.value, str(catalog["direction"])
                )
                contribution = (
                    score_number * factor_weight * effective_weights.get(category, 0.0)
                    if score_number is not None else None
                )
                rows.append(FactorLedgerRow(
                    category=category,
                    factor_id=item.factor_id,
                    raw_value=item.raw_value,
                    percentile_type=item.percentile_type,
                    ranking_pool=item.ranking_pool,
                    sample_size=item.sample_size,
                    percentile=item.percentile,
                    factor_score=_derived(score_number, as_of, now, "score.factor_cross_section.v1", "points"),
                    factor_weight=factor_weight if score_number is not None else 0.0,
                    effective_category_weight=effective_weights.get(category, 0.0),
                    contribution=_derived(contribution, as_of, now, "score.weighted_contribution.v1", "points"),
                    status="SCORED" if contribution is not None else "UNAVAILABLE",
                    note=item.note or _missing_note(category, coverage[category], minimum_coverage),
                ))

        score_available = bool(eligible)
        raw_number = sum(row.contribution.value or 0.0 for row in rows) if score_available else None
        risk_count = sum(
            row.category == "risk"
            and row.factor_score.value is not None
            and row.factor_score.value < float(self.scoring["risk_deductions"]["trigger_score_below"])
            for row in rows
        )
        deduction = risk_count * float(self.scoring["risk_deductions"]["per_trigger"])
        final_number = max(
            float(self.scoring["risk_deductions"]["minimum_final_score"]),
            raw_number - deduction,
        ) if raw_number is not None else None
        core = _core_completeness(coverage)
        p1_triggers = self._p1_triggers(template_id, market, p1 or P1Context())
        rating, color = self._rating(final_number, core, bool(p1_triggers))
        return ScoreLedger(
            symbol=symbol,
            market=market,
            template_id=template_id,
            rows=tuple(rows),
            raw_score=_derived(raw_number, as_of, now, "score.weighted_total.v1", "points"),
            risk_deduction=_derived(deduction, as_of, now, "score.risk_deduction.v1", "points"),
            final_score=_derived(final_number, as_of, now, "score.final.v1", "points"),
            display_score=round(final_number) if final_number is not None else None,
            rating=rating,
            rating_color=color,
            non_advisory=bool(self.scoring["rating_bands"]["non_advisory"]),
            core_completeness=core,
            p1_triggers=tuple(p1_triggers),
            redistribution_notes=tuple(notes),
        )

    def reference_ledger(self, symbol: str, market: str, as_of: date) -> ScoreLedger:
        now = datetime.now(timezone.utc)
        null = _derived(None, as_of, now, "score.reference_only.v1", "points")
        return ScoreLedger(
            symbol, market, None, (), null, null, null, None, "Reference only", "grey",
            True, 0.0, (), ("non-stock input/reference asset; excluded from stock scoring",), False,
        )

    def _template(self, template_id: str) -> Mapping:
        base_id = "T10" if template_id.startswith("T10") else template_id[:2]
        if template_id.startswith("T2"):
            base_id = "T2"
        matches = list(self.factor_root.glob(f"{base_id}_*.yaml"))
        if len(matches) != 1:
            raise KeyError(f"template file not found for {template_id}")
        return yaml.safe_load(matches[0].read_text(encoding="utf-8"))

    def _p1_triggers(self, template: str, market: str, p1: P1Context) -> list[str]:
        thresholds = self.scoring["p1"]
        triggers: list[str] = []
        if _number(p1.accrual_ratio) is not None and abs(_number(p1.accrual_ratio)) > float(thresholds["accrual_ratio_abnormal"]):
            ni, ocf = _number(p1.net_income), _number(p1.operating_cash_flow)
            if ni is not None and ocf is not None and ni * ocf < 0:
                triggers.append("earnings_cashflow_divergence")
        if template in {"T2A", "T9"}:
            runway = _number(p1.cash_runway_months)
            if runway is not None and runway < float(thresholds["cash_runway_months"][template]) and not p1.refinancing_arranged:
                triggers.append("cash_runway")
        dilution = _number(p1.dilution_12m)
        dilution_limit = float(thresholds["dilution_12m"].get(template, thresholds["dilution_12m"]["default"]))
        if dilution is not None and dilution > dilution_limit:
            triggers.append("dilution")
        if p1.audit_or_regulatory_flag:
            triggers.append("audit_or_regulatory")
        turnover = _number(p1.turnover_20d)
        if turnover is not None and turnover < float(thresholds["liquidity_floor"][market]):
            triggers.append("liquidity")
        if template == "T8":
            digital = thresholds["digital_assets"]
            if _number(p1.mnav) is not None and _number(p1.mnav) > float(digital["mnav_maximum"]) and p1.sustained_issuance:
                triggers.append("mnav_and_issuance")
            maturity = _number(p1.convertible_maturity_months)
            if maturity is not None and maturity <= float(digital["convertible_maturity_months"]) and not p1.refinancing_arranged:
                triggers.append("convertible_maturity")
            crypto_return = _number(p1.crypto_return_30d)
            if crypto_return is not None and crypto_return < float(digital["crypto_30d_drawdown"]):
                triggers.append("crypto_drawdown")
        return triggers

    def _rating(self, score: float | None, core: float, p1: bool) -> tuple[str, str]:
        bands = self.scoring["rating_bands"]
        completeness = self.scoring["core_completeness"]
        neutral_label = str(completeness["neutral_cap_label"])
        neutral_color = next(
            str(item["color"]) for item in bands["bands"] if item["label"] == neutral_label
        )
        if p1:
            return str(bands["p1_label"]), str(bands["p1_color"])
        if score is None:
            return neutral_label, neutral_color
        label, color = neutral_label, neutral_color
        for item in bands["bands"]:
            if score >= float(item["minimum"]):
                label, color = str(item["label"]), str(item["color"])
                break
        if core < float(completeness["neutral_cap_below"]):
            return neutral_label, neutral_color
        if core < float(completeness["watch_cap_below"]) and label in set(completeness["labels_blocked_by_watch_cap"]):
            watch_label = str(completeness["watch_cap_label"])
            watch_color = next(
                str(item["color"]) for item in bands["bands"] if item["label"] == watch_label
            )
            return watch_label, watch_color
        return label, color


def _market_weights(template: Mapping, template_id: str, market: str) -> dict[str, float]:
    if template_id in {"T2A", "T2B"}:
        profile = template["subprofiles"]["T2A_biotech_preprofit" if template_id == "T2A" else "T2B_pharma_profitable"]
        source = profile.get("market_weights") or template["market_weights"]
    elif template_id in {"T10A", "T10B"}:
        source = template["market_weights"]
    else:
        source = template["market_weights"]
    weights = {str(key): float(value) for key, value in source[market].items()}
    if abs(sum(weights.values()) - 1.0) > 0.001:
        raise ValueError(f"configured category weights do not sum to one: {template_id}/{market}")
    return weights


def _disabled(template: Mapping, template_id: str) -> dict[str, str]:
    disabled = dict(template.get("disabled_factors", {}))
    if template_id in {"T2A", "T2B"}:
        key = "T2A_biotech_preprofit" if template_id == "T2A" else "T2B_pharma_profitable"
        disabled.update(template["subprofiles"][key].get("disabled_factors", {}))
    if template_id in {"T10A", "T10B"}:
        key = "T10A_brand_consumer" if template_id == "T10A" else "T10B_agriculture_cyclical"
        disabled.update(template["subprofiles"][key].get("disabled_factors", {}))
    return disabled


def _redistribute(weights: Mapping[str, float], eligible: list[str], coverage: Mapping[str, float]) -> tuple[dict[str, float], list[str]]:
    if not eligible:
        return {key: 0.0 for key in weights}, ["no category met minimum coverage; no score inferred"]
    denominator = sum(weights[key] for key in eligible)
    effective = {key: (weights[key] / denominator if key in eligible else 0.0) for key in weights}
    notes = [
        f"{key} coverage {coverage[key]:.1%}; weight {weights[key]:.1%} redistributed proportionally"
        for key in weights if key not in eligible
    ]
    return effective, notes


def _directional_score(percentile: float | None, direction: str) -> float | None:
    if percentile is None:
        return None
    if not 0 <= percentile <= 1:
        raise ValueError("percentile must be between zero and one")
    if direction == "higher_is_better":
        return percentile * 100
    if direction == "lower_is_better":
        return (1 - percentile) * 100
    raise ValueError(f"unsupported direction: {direction}")


def _derived(value: float | None, as_of: date, fetched: datetime, method: str, unit: str) -> Value:
    return Value(value, "derived:L3-score", Tier.T3, as_of, fetched, method, unit=unit)


def _number(value: Value | None) -> float | None:
    return value.value if value is not None else None


def _core_completeness(coverage: Mapping[str, float]) -> float:
    present = [coverage[key] for key in ("valuation", "quality") if key in coverage]
    return sum(present) / len(present) if present else 0.0


def _missing_note(category: str, coverage: float, threshold: float) -> str:
    return "" if coverage >= threshold else f"{category} coverage {coverage:.1%} below configured threshold {threshold:.1%}"
