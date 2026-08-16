#!/usr/bin/env python3
"""Run the reproducible Part 3 routing, ledger, gate, and A/H checks."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import date, datetime, timezone
from itertools import cycle
from pathlib import Path

import duckdb
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.value import Tier, Value
from src.derive.base import InputFact
from src.derive.indicators.valuation import ah_premium
from src.derive.methods import method_spec_records
from src.gates.gate2 import MethodologyGate
from src.gates.gate3 import ScoringGate
from src.ingest.universe import UniverseBuilder
from src.score.engine import FactorInput, ScoreEngine
from src.score.router import RoutingFacts, TemplateRouter


AS_OF = date(2026, 8, 14)
FETCHED = datetime(2026, 8, 16, tzinfo=timezone.utc)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", type=Path, default=Path.home() / "Desktop")
    parser.add_argument("--output", type=Path, default=ROOT / "results/part3")
    args = parser.parse_args()
    universe = UniverseBuilder(input_dir=args.input_dir).build()
    readable = bool(universe.file_summaries) and all(item["readable"] for item in universe.file_summaries)
    if not readable or len(universe.records) != 143:
        raise RuntimeError(f"approved universe unavailable or not 143: readable={readable}, n={len(universe.records)}")

    router = TemplateRouter()
    engine = ScoreEngine()
    args.output.mkdir(parents=True, exist_ok=True)
    ledger_dir = args.output / "ledgers"
    routes = [
        router.route(RoutingFacts(record.symbol, record.market, record.asset_type))
        for record in universe.records
    ]
    route_by_symbol = {item.symbol: item for item in routes}
    market_by_symbol = {item.symbol: item.market for item in universe.records}
    valuation_facts = _valuation_facts()
    ledgers = []
    for record, route in zip(universe.records, routes):
        if not route.routed:
            raise RuntimeError(f"unrouted security: {record.symbol}")
        if not route.scoring_eligible:
            ledger = engine.reference_ledger(record.symbol, record.market, AS_OF)
        else:
            missing_inputs = _missing_inputs(
                engine,
                route.template_id or "",
                record.market,
                record.symbol,
                route_by_symbol,
                market_by_symbol,
                valuation_facts,
            )
            ledger = engine.score(
                symbol=record.symbol,
                market=record.market,
                template_id=route.template_id or "",
                factors=missing_inputs,
                as_of=AS_OF,
            )
        ledger.write(ledger_dir)
        ledgers.append(ledger)

    gate2 = MethodologyGate().run(method_spec_records(), executed_at=FETCHED)
    gate3 = ScoringGate().run(ledgers, executed_at=FETCHED)
    ah = _ah_checks()
    stock_ledgers = [item for item in ledgers if item.scoring_eligible]
    sampled = stock_ledgers[:20]
    summary = {
        "as_of": AS_OF.isoformat(),
        "universe": {
            "total": len(universe.records),
            "stocks": sum(item.asset_type == "STOCK" for item in universe.records),
            "reference_assets": sum(item.asset_type != "STOCK" for item in universe.records),
        },
        "routing": {
            "routed": sum(item.routed for item in routes),
            "by_template": dict(sorted(Counter(item.template_id or "REFERENCE_ONLY" for item in routes).items())),
            "by_stage": dict(sorted(Counter(item.stage for item in routes).items())),
            "automatic_four_quarter_inputs_available": 0,
        },
        "ledgers": {
            "total": len(ledgers),
            "balanced": sum(item.ledger_balances for item in ledgers),
            "numeric_scores": sum(item.final_score.value is not None for item in ledgers),
            "null_scores_no_inference": sum(item.final_score.value is None for item in ledgers),
            "sampled_drilldown": len(sampled),
            "sampled_drilldown_intact": sum(all(row.drill_down_intact for row in item.rows) for item in sampled),
        },
        "gate2": gate2.to_dict(),
        "gate3": gate3.to_dict(),
        "ah_cross_list": ah,
    }
    (args.output / "validation.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _missing_inputs(
    engine: ScoreEngine,
    template_id: str,
    market: str,
    symbol: str,
    route_by_symbol: dict,
    market_by_symbol: dict[str, str],
    valuation_facts: dict,
) -> tuple[FactorInput, ...]:
    template = engine._template(template_id)
    if template_id == "T2A":
        profile = template["subprofiles"]["T2A_biotech_preprofit"]
        factors = profile["factors"]
        weights = profile["market_weights"][market]
    elif template_id == "T2B":
        profile = template["subprofiles"]["T2B_pharma_profitable"]
        factors = profile["factors"]
        weights = template["market_weights"][market]
    elif template_id in {"T10A", "T10B"}:
        key = "T10A_brand_consumer" if template_id == "T10A" else "T10B_agriculture_cyclical"
        factors = template["subprofiles"][key]["factors"]
        weights = template["market_weights"][market]
    else:
        factors = template["factors"]
        weights = template["market_weights"][market]
    selected = cycle(factors)
    rows = []
    for category in weights:
        factor_id = next(selected)
        metric_key = _metric_key(factor_id)
        raw_number = valuation_facts.get(symbol, {}).get(metric_key) if metric_key else None
        sample_size = sum(
            market_by_symbol[candidate] == market
            and route.template_id == template_id
            and valuation_facts.get(candidate, {}).get(metric_key) is not None
            for candidate, route in route_by_symbol.items()
        ) if metric_key else 0
        raw = _value(raw_number, f"Part2.selfbuilt.{metric_key}" if metric_key else f"unavailable:{factor_id}", "raw")
        percentile = _value(None, "score.factor_cross_section.v1", "percentile")
        rows.append(FactorInput(
            factor_id, category, raw, percentile, "CROSS_SECTION",
            f"L3:{market}:{template_id}:{factor_id}", sample_size,
            f"Same-market/same-template valid sample N={sample_size}<30; weight not inferred.",
        ))
    return tuple(rows)


def _valuation_facts() -> dict[str, dict[str, float | None]]:
    output: dict[str, dict[str, float | None]] = {}
    cn = pd.read_csv(ROOT / "phase0_zero_cost/results_v2/a_share_selfbuilt_valuation.csv")
    for row in cn.to_dict("records"):
        output[str(row["ticker"])] = {
            "pe": _finite(row["latest_pe_ttm"]),
            "pb": _finite(row["latest_pb"]),
            "ps": _finite(row["latest_ps_ttm"]),
            "roe": _finite(row["latest_roe_ttm"]),
        }
    global_frame = pd.read_csv(ROOT / "phase0_zero_cost/results_v2/global_current_selfbuilt_valuation.csv")
    for row in global_frame.to_dict("records"):
        output[str(row["ticker"])] = {
            "pe": _finite(row["pe_ttm_selfbuilt"]),
            "pb": _finite(row["pb_selfbuilt"]),
            "ps": _finite(row["ps_ttm_selfbuilt"]),
            "roe": _finite(row["roe_selfbuilt"]),
        }
    return output


def _metric_key(factor_id: str) -> str | None:
    return {
        "valuation.pe_percentile.v1": "pe",
        "valuation.pb_percentile.v1": "pb",
        "valuation.ps_percentile.v1": "ps",
        "quality.roe_ttm.v2": "roe",
    }.get(factor_id)


def _finite(value) -> float | None:
    return float(value) if pd.notna(value) else None


def _ah_checks() -> list[dict]:
    prices = _latest_prices()
    global_values = pd.read_csv(ROOT / "phase0_zero_cost/results_v2/global_current_selfbuilt_valuation.csv").set_index("ticker")
    pairs = [
        ("603993.SH/3993.HK", prices["603993.SH"], 1 / float(global_values.loc["3993.HK", "fx_to_financial_currency"]), prices["3993.HK"], "CNY_to_HKD"),
        ("PONY/2026.HK", prices["PONY"], 1 / float(global_values.loc["2026.HK", "fx_to_financial_currency"]), prices["2026.HK"], "USD_to_HKD"),
    ]
    output = []
    for name, first, fx, second, fx_name in pairs:
        result = ah_premium(
            InputFact("primary_price", _value(first, "warehouse.daily_prices.close_raw", "price")),
            InputFact(fx_name, _value(fx, "phase0.global_current.fx_to_financial_currency", "fx")),
            InputFact("secondary_price", _value(second, "warehouse.daily_prices.close_raw", "price")),
            as_of=AS_OF,
        )
        output.append({
            "pair": name,
            "as_of": AS_OF.isoformat(),
            "premium": result.value.value,
            "same_day": result.metadata["same_day"],
            "inputs": [item.value.to_record() for item in result.inputs],
        })
    return output


def _latest_prices() -> dict[str, float]:
    connection = duckdb.connect(str(ROOT / "phase0_zero_cost/warehouse/catalog.duckdb"), read_only=True)
    output = {}
    for ticker in ("603993.SH", "3993.HK", "PONY", "2026.HK"):
        row = connection.execute(
            "select date, close_raw from daily_prices where filename ilike ? order by date desc limit 1",
            [f"%/{ticker}.parquet"],
        ).fetchone()
        if row is None or row[0].date() != AS_OF:
            raise RuntimeError(f"same-day A/H price unavailable: {ticker}")
        output[ticker] = float(row[1])
    return output


def _value(number: float | None, method: str, unit: str) -> Value:
    return Value(number, "Part3 acceptance evidence", Tier.T3, AS_OF, FETCHED, method, unit=unit)


if __name__ == "__main__":
    raise SystemExit(main())
