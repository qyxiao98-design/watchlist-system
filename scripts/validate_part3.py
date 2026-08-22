#!/usr/bin/env python3
"""Run the reproducible Part 3 routing, ledger, gate, and A/H checks."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import date, datetime, timezone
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
from src.derive.percentile import time_series_percentile
from src.gates.gate2 import MethodologyGate
from src.gates.gate3 import ScoringGate
from src.ingest.universe import UniverseBuilder
from src.score.engine import FactorInput, ScoreEngine
from src.score.coverage import calculate_d12
from src.score.router import RoutingFacts, TemplateRouter
from src.ingest.warehouse import Warehouse


AS_OF = date(2026, 8, 20)
FETCHED = datetime(2026, 8, 20, 23, 59, tzinfo=timezone.utc)


def main() -> int:
    global AS_OF, FETCHED
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", type=Path, default=Path.home() / "Desktop")
    parser.add_argument("--aug-file", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "results/part3")
    parser.add_argument("--as-of", type=date.fromisoformat, default=AS_OF)
    args = parser.parse_args()
    AS_OF = args.as_of
    FETCHED = datetime.now(timezone.utc)
    universe = UniverseBuilder(
        input_dir=args.input_dir,
        file_overrides={"AUG": args.aug_file} if args.aug_file else None,
    ).build()
    readable = bool(universe.file_summaries) and all(item["readable"] for item in universe.file_summaries)
    if not readable:
        raise RuntimeError(f"approved universe unavailable: readable={readable}")

    router = TemplateRouter()
    engine = ScoreEngine()
    args.output.mkdir(parents=True, exist_ok=True)
    ledger_dir = args.output / "ledgers"
    routes = [
        router.route(RoutingFacts(record.symbol, record.market, record.asset_type))
        for record in universe.records
    ]
    ledgers = []
    for record, route in zip(universe.records, routes):
        if not route.routed or not route.scoring_eligible:
            ledger = engine.reference_ledger(record.symbol, record.market, AS_OF)
        else:
            factor_inputs = _available_inputs(engine, route.template_id or "", record.market, record.symbol)
            ledger = engine.score(
                symbol=record.symbol,
                market=record.market,
                template_id=route.template_id or "",
                factors=factor_inputs,
                as_of=AS_OF,
            )
        ledger.write(ledger_dir)
        ledgers.append(ledger)

    gate2 = MethodologyGate().run(method_spec_records(), executed_at=FETCHED)
    gate3 = ScoringGate().run(ledgers, executed_at=FETCHED)
    ah = _ah_checks()
    stock_symbols = {
        item.symbol for item in universe.records if item.asset_type == "STOCK"
    }
    stock_ledgers = [item for item in ledgers if item.symbol in stock_symbols]
    scored_symbols = {
        item.symbol for item in stock_ledgers if item.final_score.value is not None
    }
    pending_symbols = set(Warehouse().pending_backfill_symbols())
    negative_profit_symbols = _negative_profit_symbols() & stock_symbols
    insufficient_history_symbols = {
        item.symbol for item in stock_ledgers
        if item.final_score.value is None
    } - pending_symbols - negative_profit_symbols
    d12 = calculate_d12(
        stock_symbols=stock_symbols,
        scored_symbols=scored_symbols,
        pending_symbols=pending_symbols,
        negative_profit_symbols=negative_profit_symbols,
        insufficient_history_symbols=insufficient_history_symbols,
    )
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
            "unrouted": [item.symbol for item in routes if not item.routed],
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
            "numeric_stock_ratio_pct": d12.full_ratio_pct,
            "d12": d12.to_dict(),
        },
        "gate2": gate2.to_dict(),
        "gate3": gate3.to_dict(),
        "ah_cross_list": ah,
    }
    (args.output / "validation.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _available_inputs(
    engine: ScoreEngine, template_id: str, market: str, symbol: str,
) -> tuple[FactorInput, ...]:
    active = set(_template_factors(engine, template_id))
    available: dict[str, FactorInput] = {}
    prices = _price_history(symbol)
    as_of_frame = prices.loc[prices["date"] <= pd.Timestamp(AS_OF)].copy() if not prices.empty else pd.DataFrame()
    if "technical.relative_strength_30d.v1" in active and not as_of_frame.empty:
        benchmark = _benchmark_history(market)
        aligned = as_of_frame[["date", "close_qfq"]].merge(benchmark, on="date", how="inner").dropna()
        aligned["relative_strength"] = (
            aligned["close_qfq"].pct_change(29) - aligned["benchmark_close"].pct_change(29)
        )
        series = aligned.dropna(subset=["relative_strength"])
        if not series.empty:
            history = [
                _dated_value(float(item.relative_strength), item.date.date(), "technical.relative_strength_30d.history.v1", "excess_return")
                for item in series.itertuples()
            ]
            current = history[-1]
            result = time_series_percentile(
                current, history, as_of=AS_OF,
                method_id="percentile.time_series.relative_strength_30d.v1",
                window_years=3, minimum_observations=250, exclude_negative=False,
            )
            available["technical.relative_strength_30d.v1"] = FactorInput(
                "technical.relative_strength_30d.v1", "technical", current,
                result.metric.value, "TIME_SERIES", result.pool_name,
                result.sample_size, result.annotation or "",
            )
    if "flow.turnover_20d.v1" in active and not as_of_frame.empty:
        amount_source = (
            as_of_frame["amount_raw"]
            if "amount_raw" in as_of_frame
            else pd.Series(index=as_of_frame.index, dtype=float)
        )
        amount = pd.to_numeric(amount_source, errors="coerce")
        if amount.notna().sum() < 20:
            amount = (
                pd.to_numeric(as_of_frame["close_raw"], errors="coerce")
                * pd.to_numeric(as_of_frame["volume_raw"], errors="coerce")
            )
        valid = amount.dropna()
        turnover = float(valid.iloc[-20:].mean()) if len(valid) >= 20 else None
        raw = _value(turnover, "flow.turnover_20d.from_daily_bars.v1", "currency_amount_per_day")
        available["flow.turnover_20d.v1"] = FactorInput(
            "flow.turnover_20d.v1", "flow", raw,
            _value(None, "threshold.no_percentile.v1", "percentile"),
            None, None, len(valid.iloc[-20:]), "20-day average traded amount",
        )
    rows: list[FactorInput] = []
    for factor_id in _template_factors(engine, template_id):
        if factor_id in available:
            rows.append(available[factor_id])
            continue
        catalog = engine.base["factors"][factor_id]
        method = str(catalog["scoring_method"])
        rows.append(FactorInput(
            factor_id, str(catalog["category"]),
            _value(None, f"unavailable:{factor_id}", "raw"),
            _value(None, "score.unavailable_percentile.v1", "percentile"),
            "TIME_SERIES" if method == "time_series_percentile" else None,
            "自身(0个PIT样本)" if method == "time_series_percentile" else None,
            0, "历史不足(N=0)" if method == "time_series_percentile" else "原始值不可用",
        ))
    return tuple(rows)


def _template_factors(engine: ScoreEngine, template_id: str) -> list[str]:
    template = engine._template(template_id)
    if template_id in {"T2A", "T2B"}:
        key = "T2A_biotech_preprofit" if template_id == "T2A" else "T2B_pharma_profitable"
        return list(template["subprofiles"][key]["factors"])
    if template_id in {"T10A", "T10B"}:
        key = "T10A_brand_consumer" if template_id == "T10A" else "T10B_agriculture_cyclical"
        return list(template["subprofiles"][key]["factors"])
    return list(template["factors"])


def _price_history(symbol: str) -> pd.DataFrame:
    candidates = [
        ROOT / "data/part3_r2/market_data" / f"{symbol}.parquet",
        ROOT / "phase0_zero_cost/warehouse/parquet/market_data" / f"{symbol}.parquet",
    ]
    path = next((item for item in candidates if item.is_file()), None)
    if path is None:
        return pd.DataFrame()
    frame = pd.read_parquet(path)
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce").dt.normalize()
    return frame.sort_values("date")


def _benchmark_history(market: str) -> pd.DataFrame:
    if market == "CN":
        frame = _price_history("000001.SH")[["date", "close_qfq"]].rename(columns={"close_qfq": "benchmark_close"})
    else:
        frame = pd.read_parquet(ROOT / f"phase0_zero_cost/cache_v2/market_calendars/{market}.parquet")
        frame = frame.rename(columns={"close": "benchmark_close"})
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce").dt.normalize()
    return frame[["date", "benchmark_close"]].dropna().sort_values("date")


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
    augmented = ROOT / "data/part3_r2/selfbuilt_valuation.csv"
    if augmented.is_file():
        for row in pd.read_csv(augmented).to_dict("records"):
            output[str(row["ticker"])] = {
                "pe": _finite(row["pe_ttm_selfbuilt"]),
                "pb": _finite(row["pb_selfbuilt"]),
                "ps": _finite(row["ps_ttm_selfbuilt"]),
                "roe": _finite(row["roe_selfbuilt"]),
            }
    return output


def _negative_profit_symbols() -> set[str]:
    symbols: set[str] = set()
    paths = [
        ROOT / "phase0_zero_cost/results_v2/global_current_selfbuilt_valuation.csv",
        ROOT / "data/part3_r2/selfbuilt_valuation.csv",
    ]
    for path in paths:
        if not path.is_file():
            continue
        frame = pd.read_csv(path)
        ticker_column = "ticker"
        if ticker_column not in frame or "net_income_ttm" not in frame:
            continue
        income = pd.to_numeric(frame["net_income_ttm"], errors="coerce")
        symbols.update(frame.loc[income <= 0, ticker_column].astype(str))
    return symbols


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


def _dated_value(number: float | None, as_of: date, method: str, unit: str) -> Value:
    return Value(number, "Part3 acceptance evidence", Tier.T3, as_of, FETCHED, method, unit=unit)


if __name__ == "__main__":
    raise SystemExit(main())
