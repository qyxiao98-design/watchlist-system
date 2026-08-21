#!/usr/bin/env python3
"""Reproduce C1 ranking-pool coverage by market and scoring template."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.derive.ranking_pool import (
    assess_sample_size,
    configured_pool_selections,
    load_ranking_pool_config,
)
from src.ingest.universe import UniverseBuilder
from src.score.router import RoutingFacts, TemplateRouter


METRIC_COLUMNS = {
    "CN": {
        "PE": "latest_pe_ttm",
        "PB": "latest_pb",
        "PS": "latest_ps_ttm",
        "ROE": "latest_roe_ttm",
    },
    "HK": {
        "PE": "pe_ttm_selfbuilt",
        "PB": "pb_selfbuilt",
        "PS": "ps_ttm_selfbuilt",
        "ROE": "roe_selfbuilt",
    },
    "US": {
        "PE": "pe_ttm_selfbuilt",
        "PB": "pb_selfbuilt",
        "PS": "ps_ttm_selfbuilt",
        "ROE": "roe_selfbuilt",
    },
}


def _load_universe(root: Path, input_dir: Path | str | None) -> tuple[Any, dict[str, str]]:
    aug_file = os.environ.get("WATCHLIST_AUG_FILE")
    result = UniverseBuilder(
        config_path=root / "config/universe.yaml",
        dual_listings_path=root / "config/dual_listings.yaml",
        input_dir=input_dir,
        file_overrides={"AUG": aug_file} if aug_file else None,
    ).build()
    unreadable = [item for item in result.file_summaries if not item["readable"]]
    if unreadable:
        detail = "; ".join(f"{item['label']}: {item['error']}" for item in unreadable)
        raise FileNotFoundError(f"C1 requires the approved universe inputs; {detail}")

    router = TemplateRouter(root / "config/template_routing.yaml")
    routes: dict[str, str] = {}
    for record in result.records:
        if record.asset_type != "STOCK" or record.market not in METRIC_COLUMNS:
            continue
        routed = router.route(RoutingFacts(
            symbol=record.symbol,
            market=record.market,
            asset_type=record.asset_type,
        ))
        routes[record.symbol] = routed.template_id or "UNRESOLVED"
    return result, routes


def _metric_coverage(
    frame: pd.DataFrame,
    columns: dict[str, str],
    sample_rules: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    output: dict[str, dict[str, Any]] = {}
    for metric, column in columns.items():
        sample_size = int(frame[column].notna().sum()) if column in frame else 0
        assessment = assess_sample_size(
            sample_size,
            normal_minimum=int(sample_rules["normal_minimum"]),
            caution_minimum=int(sample_rules["caution_minimum"]),
            caution_label=str(sample_rules["caution_label"]),
        )
        output[metric] = {
            "n": sample_size,
            "display_reference_percentile": assessment.usable,
            "disposition": assessment.disposition.value,
            "annotation": assessment.annotation,
        }
    return output


def build_c1_snapshot(
    root: Path | str = ROOT,
    *,
    input_dir: Path | str | None = None,
) -> dict[str, Any]:
    root = Path(root).resolve()
    config = load_ranking_pool_config(root / "config/ranking_pools.yaml")
    selections = configured_pool_selections(config)
    universe, route_map = _load_universe(root, input_dir)
    sample_rules = dict(config["sample_rules"])
    output: dict[str, Any] = {
        "config_version": config["config_version"],
        "universe_total": len(universe.records),
        "stock_total": sum(item.asset_type == "STOCK" for item in universe.records),
        "markets": {},
    }

    for market, selection in selections.items():
        source_path = root / selection.source_artifact
        frame = pd.read_csv(source_path)
        if "market" in frame.columns:
            frame = frame.loc[frame["market"] == market].copy()
        ticker_column = "ticker" if "ticker" in frame.columns else "symbol"
        if ticker_column not in frame.columns:
            raise ValueError(f"{market} source artifact has no ticker/symbol column")
        columns = METRIC_COLUMNS[market]
        missing = [column for column in columns.values() if column not in frame.columns]
        if missing:
            raise ValueError(f"{market} source artifact missing columns: {missing}")

        market_symbols = {
            item.symbol
            for item in universe.records
            if item.asset_type == "STOCK" and item.market == market
        }
        frame = frame.loc[frame[ticker_column].isin(market_symbols)].copy()
        frame["template_id"] = frame[ticker_column].map(route_map).fillna("UNRESOLVED")
        templates = sorted({route_map[symbol] for symbol in market_symbols})
        template_payload: dict[str, Any] = {}
        for template_id in templates:
            active_symbols = {
                symbol for symbol in market_symbols if route_map[symbol] == template_id
            }
            subset = frame.loc[frame["template_id"] == template_id]
            template_payload[template_id] = {
                "active_stocks": len(active_symbols),
                "selfbuilt_rows": int(len(subset)),
                "metrics": _metric_coverage(subset, columns, sample_rules),
            }

        output["markets"][market] = {
            "selected_level": selection.level.value,
            "pool_name": selection.name,
            "active_stocks": len(market_symbols),
            "selfbuilt_rows": int(len(frame)),
            "metrics": _metric_coverage(frame, columns, sample_rules),
            "by_template": template_payload,
            "source_artifact": selection.source_artifact,
            "technical_debt": "L1 full-market snapshot remains unavailable",
        }
    return output


def render_markdown(payload: dict[str, Any]) -> str:
    lines = [
        "# C1 排名池可得性验证报告 r2",
        "",
        "> 本报告为新增版本，不覆盖 `docs/排名池验证报告.md`。横截面仅为参考副列，不参与主分数。",
        "",
        f"活跃池共 {payload['universe_total']} 个标的，其中股票 {payload['stock_total']} 只。",
        "",
        "## 1. 市场总池",
        "",
        "| 市场 | 活跃股票 | 自建估值行 | PE N | PB N | PS N | ROE N |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for market, item in payload["markets"].items():
        metrics = item["metrics"]
        lines.append(
            f"| {market} | {item['active_stocks']} | {item['selfbuilt_rows']} | "
            f"{metrics['PE']['n']} | {metrics['PB']['n']} | {metrics['PS']['n']} | "
            f"{metrics['ROE']['n']} |"
        )

    lines.extend([
        "",
        "## 2. 市场与模板子池",
        "",
        "| 市场 | 模板 | 活跃股票 | 自建估值行 | PE | PB | PS | ROE |",
        "|---|---|---:|---:|---|---|---|---|",
    ])
    displayable = 0
    combinations = 0
    for market, item in payload["markets"].items():
        for template_id, detail in item["by_template"].items():
            combinations += 1
            metric_cells = []
            for metric in ("PE", "PB", "PS", "ROE"):
                metric_item = detail["metrics"][metric]
                if metric_item["display_reference_percentile"]:
                    displayable += 1
                    marker = "可显示"
                else:
                    marker = "隐藏"
                metric_cells.append(f"{metric_item['n']} ({marker})")
            lines.append(
                f"| {market} | {template_id} | {detail['active_stocks']} | "
                f"{detail['selfbuilt_rows']} | {' | '.join(metric_cells)} |"
            )

    lines.extend([
        "",
        "## 3. 结论",
        "",
        f"- 共 {combinations} 个市场×模板组合、{combinations * 4} 个参考因子子池；"
        f"其中 {displayable} 个达到 N≥30，可显示横截面参考列。",
        "- 市场总数达到 N≥30，不代表同市场同模板子池达标；评分引擎不得跨模板借样本。",
        "- L1 全市场快照仍未解决，本报告继续使用 L3 观察池作为显式降级证据。",
        "- N<30 的横截面副列隐藏，不报错、不降级，也不影响主分数。",
        "",
    ])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/c1-ranking-pools-r2.json")
    parser.add_argument("--report", type=Path, default=ROOT / "docs/排名池验证报告-r2.md")
    parser.add_argument("--input-dir", type=Path)
    parser.add_argument("--aug-file", type=Path)
    args = parser.parse_args()
    if args.aug_file:
        os.environ["WATCHLIST_AUG_FILE"] = str(args.aug_file)
    payload = build_c1_snapshot(ROOT, input_dir=args.input_dir)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(render_markdown(payload), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
