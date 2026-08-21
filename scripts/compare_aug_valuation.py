#!/usr/bin/env python3
"""Compare AUG T3 snapshots with independent self-built valuation facts."""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ingest.universe import UniverseBuilder


COMPARISONS = {
    "current_price": "price",
    "pe_ttm": "pe_ttm_selfbuilt",
    "pb_mrq": "pb_selfbuilt",
    "ps_ttm": "ps_ttm_selfbuilt",
}


def _read_optional(path: Path) -> pd.DataFrame:
    if not path.is_file() or path.stat().st_size == 0:
        return pd.DataFrame()
    try:
        return pd.read_csv(path)
    except pd.errors.EmptyDataError:
        return pd.DataFrame()


def load_selfbuilt(root: Path) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    cn = _read_optional(root / "phase0_zero_cost/results_v2/a_share_selfbuilt_valuation.csv")
    if not cn.empty:
        cn = cn.rename(columns={
            "latest_pe_ttm": "pe_ttm_selfbuilt", "latest_pb": "pb_selfbuilt",
            "latest_ps_ttm": "ps_ttm_selfbuilt", "latest_roe_ttm": "roe_selfbuilt",
        })
        cn["market"] = "CN"
        frames.append(cn)
    global_frame = _read_optional(root / "phase0_zero_cost/results_v2/global_current_selfbuilt_valuation.csv")
    if not global_frame.empty:
        frames.append(global_frame)
    incremental = _read_optional(root / "data/part3_r2/selfbuilt_valuation.csv")
    if not incremental.empty:
        frames.append(incremental)
    if not frames:
        return pd.DataFrame()
    output = pd.concat(frames, ignore_index=True, sort=False)
    return output.drop_duplicates("ticker", keep="last").set_index("ticker")


def build_comparison(
    root: Path, *, input_dir: Path | str | None = None,
    aug_file: Path | str | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    universe = UniverseBuilder(
        input_dir=input_dir,
        file_overrides={"AUG": aug_file} if aug_file else None,
    ).build()
    unreadable = [item for item in universe.file_summaries if not item["readable"]]
    if unreadable:
        raise FileNotFoundError(f"approved universe inputs unavailable: {unreadable}")
    selfbuilt = load_selfbuilt(root)
    rows: list[dict[str, Any]] = []
    for snapshot in universe.imported_valuation_snapshots:
        imported = asdict(snapshot)
        local = selfbuilt.loc[snapshot.symbol].to_dict() if snapshot.symbol in selfbuilt.index else {}
        row: dict[str, Any] = {
            "ticker": snapshot.symbol, "financial_basis": snapshot.financial_basis,
            "remark": snapshot.remark, "imported_as_of": snapshot.as_of,
            "selfbuilt_financial_as_of": local.get("financial_as_of_date"),
            "price_currency": local.get("price_currency"),
            "financial_currency": local.get("financial_currency"),
            "selfbuilt_pe_status": local.get("pe_status"),
        }
        for imported_field, selfbuilt_field in COMPARISONS.items():
            imported_value = imported.get(imported_field)
            selfbuilt_value = local.get(selfbuilt_field)
            if pd.isna(imported_value):
                imported_value = None
            if pd.isna(selfbuilt_value):
                selfbuilt_value = None
            difference = (
                (float(imported_value) - float(selfbuilt_value)) / abs(float(selfbuilt_value)) * 100
                if imported_value is not None and selfbuilt_value not in {None, 0} else None
            )
            row[f"imported_{imported_field}"] = imported_value
            row[f"selfbuilt_{imported_field}"] = selfbuilt_value
            row[f"difference_{imported_field}_pct"] = difference
        rows.append(row)
    detail = pd.DataFrame(rows)

    summary_rows: list[dict[str, Any]] = []
    difference_columns = [f"difference_{field}_pct" for field in COMPARISONS]
    for basis, group in detail.groupby("financial_basis", dropna=False):
        values = group[difference_columns].apply(pd.to_numeric, errors="coerce").stack()
        summary_rows.append({
            "financial_basis": basis, "symbols": len(group), "comparable_cells": int(values.notna().sum()),
            "median_difference_pct": float(values.median()) if not values.empty else None,
            "median_absolute_difference_pct": float(values.abs().median()) if not values.empty else None,
            "over_30pct_cells": int((values.abs() > 30).sum()) if not values.empty else 0,
        })
    return detail, pd.DataFrame(summary_rows)


def _reason(row: pd.Series, metric: str) -> str:
    basis = str(row.get("financial_basis") or "")
    if row.get("price_currency") and row.get("financial_currency") and row["price_currency"] != row["financial_currency"]:
        return "价格币种与报表币种不同，优先复核汇率时点和单位"
    if "一季报" in basis or "中报" in basis:
        return "导入值使用单期财报基准，自建值使用 TTM/最近权益，口径与时点不同"
    if metric == "current_price":
        return "导入文件日期与自建行情日期不同"
    return "优先复核 TTM 组成、股本时点与报告币种；证据不足时不判定计算错误"


def render_report(detail: pd.DataFrame, summary: pd.DataFrame) -> str:
    lines = [
        "# AUG 导入值与自建值差异报告",
        "",
        "> AUG 数据仅为 `source=AUG_excel`、`tier=T3` 的独立快照；未写入事实层，也未参与主评分。",
        "",
        "## 1. 按财报基准汇总",
        "",
        "| 财报基准 | 标的数 | 可比数据格 | 差异中位数 | 绝对差异中位数 | 绝对差异>30% |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for row in summary.itertuples(index=False):
        median = "不可计算" if pd.isna(row.median_difference_pct) else f"{row.median_difference_pct:.2f}%"
        absolute = "不可计算" if pd.isna(row.median_absolute_difference_pct) else f"{row.median_absolute_difference_pct:.2f}%"
        lines.append(
            f"| {row.financial_basis} | {row.symbols} | {row.comparable_cells} | {median} | "
            f"{absolute} | {row.over_30pct_cells} |"
        )

    lines.extend(["", "## 2. 绝对差异超过 30%", ""])
    outliers = []
    for _, row in detail.iterrows():
        for field in COMPARISONS:
            value = row.get(f"difference_{field}_pct")
            if pd.notna(value) and abs(float(value)) > 30:
                outliers.append((row, field, float(value)))
    if not outliers:
        lines.append("无可比项超过 30%，或自建值尚不可用。")
    else:
        lines.extend([
            "| 标的 | 财报基准 | 指标 | 导入值 | 自建值 | 差异 | 初步原因 |",
            "|---|---|---|---:|---:|---:|---|",
        ])
        for row, field, value in outliers:
            lines.append(
                f"| {row['ticker']} | {row['financial_basis']} | {field} | "
                f"{row[f'imported_{field}']} | {row[f'selfbuilt_{field}']} | {value:.2f}% | {_reason(row, field)} |"
            )

    lines.extend(["", "## 3. 亏损备注交叉检查", ""])
    loss_rows = detail.loc[detail["remark"].fillna("").str.contains("亏损")]
    if loss_rows.empty:
        lines.append("AUG 未标注亏损标的。")
    else:
        lines.extend(["| 标的 | AUG 备注 | 自建 PE 状态 | 结论 |", "|---|---|---|---|"])
        for row in loss_rows.itertuples(index=False):
            status = row.selfbuilt_pe_status
            conclusion = (
                "一致" if status == "NOT_MEANINGFUL_NEGATIVE_EARNINGS"
                else "待自建利润数据回填" if pd.isna(status)
                else "不一致，需复核"
            )
            lines.append(f"| {row.ticker} | {row.remark} | {status if pd.notna(status) else '不可用'} | {conclusion} |")

    lines.extend([
        "",
        "## 4. 限制",
        "",
        "- 差异仅在导入值、自建值均存在且自建值非零时计算。",
        "- PEG、EPS 与预测净利同比当前没有同口径自建值，不计算差异。",
        "- 本轮外部网络不可用，AUG 独有标的尚无自建值；报告只比较与既有名单重叠的标的。",
        "",
    ])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path)
    parser.add_argument("--aug-file", type=Path)
    parser.add_argument("--detail", type=Path, default=ROOT / "data/part3_r2/imported_vs_selfbuilt.csv")
    parser.add_argument("--report", type=Path, default=ROOT / "docs/导入值与自建值差异报告.md")
    args = parser.parse_args()
    if args.aug_file:
        os.environ["WATCHLIST_AUG_FILE"] = str(args.aug_file)
    detail, summary = build_comparison(ROOT, input_dir=args.input_dir, aug_file=args.aug_file)
    args.detail.parent.mkdir(parents=True, exist_ok=True)
    detail.to_csv(args.detail, index=False, encoding="utf-8-sig")
    args.report.write_text(render_report(detail, summary), encoding="utf-8")
    print(summary.to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
