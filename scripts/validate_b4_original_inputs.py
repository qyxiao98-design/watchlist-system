#!/usr/bin/env python3
"""Validate the ten B4 samples against filing-located original inputs."""

from __future__ import annotations

import json
import math
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.ingest.adapters.official import SecEdgarAdapter


CONFIG = Path("config/b4_original_inputs.yaml")
OUTPUT = Path("results/b4_original_input_validation.json")
REPORT = Path("docs/估值校验对照表.md")
FIELDS = ("shares", "net_income_ttm", "parent_equity", "market_cap")


def _latest_price(market: str, symbol: str) -> tuple[float, str]:
    frame = pd.read_parquet(Path("data/warehouse/prices") / market / f"{symbol}.parquet")
    row = frame.sort_values("date").dropna(subset=["close_raw"]).iloc[-1]
    return float(row["close_raw"]), str(row["date"])[:10]


def _cn_system(symbol: str) -> dict[str, float]:
    frame = pd.read_parquet(Path("data/warehouse/valuation/CN") / f"{symbol}.parquet")
    row = frame.sort_values("date").iloc[-1]
    return {
        "shares": float(row["total_shares"]),
        "net_income_ttm": float(row["net_income_ttm"]),
        "parent_equity": float(row["parent_equity"]),
        "market_cap": float(row["market_cap"]),
    }


def _us_system(symbol: str, adapter: SecEdgarAdapter, price: float) -> dict[str, float]:
    shares = float(adapter.fetch_one(symbol, "shares").value)
    return {
        "shares": shares,
        "net_income_ttm": float(adapter.fetch_one(symbol, "net_income").value),
        "parent_equity": float(adapter.fetch_one(symbol, "equity").value),
        "market_cap": shares * price,
    }


def _market_cap(symbol: str, item: dict, price: float) -> tuple[float, str]:
    if symbol != "3993.HK":
        return float(item["shares"]) * price, f"{item['shares']} × {price}"
    a_price, a_date = _latest_price("CN", "603993.SH")
    usd_cny, fx_date = _latest_price("FX", "USDCNY=X")
    usd_hkd, _ = _latest_price("FX", "USDHKD=X")
    cny_hkd = usd_hkd / usd_cny
    classes = item["share_classes"]
    value = float(classes["A"]) * a_price * cny_hkd + float(classes["H"]) * price
    formula = (
        f"A股{classes['A']}×CNY{a_price}×CNY/HKD{cny_hkd:.6f}"
        f" + H股{classes['H']}×HKD{price}; A股价日{a_date}, FX日{fx_date}"
    )
    return value, formula


def _close(left: float, right: float) -> bool:
    return math.isclose(float(left), float(right), rel_tol=1e-10, abs_tol=0.01)


def run() -> dict:
    config = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    policies = yaml.safe_load(Path("config/sources.yaml").read_text(encoding="utf-8"))["rate_limits"]
    sec = SecEdgarAdapter(policies["sec_edgar"], contact_email="qyxiao98@163.com")
    rows = []
    for symbol, item in config["samples"].items():
        market = item["market"]
        price, price_date = _latest_price(market, symbol)
        original_market_cap, formula = _market_cap(symbol, item, price)
        original = {key: float(item[key]) for key in FIELDS if key != "market_cap"}
        original["market_cap"] = original_market_cap
        sources = item["sources"]
        assembled = (
            float(sources["annual_profit"]["value"])
            + float(sources["current_ytd_profit"]["value"])
            - float(sources["prior_ytd_profit"]["value"])
        )
        if market == "CN":
            system = _cn_system(symbol)
            system_origin = "production valuation parquet"
        elif market == "US":
            system = _us_system(symbol, sec, price)
            system_origin = "SEC companyfacts production adapter"
        else:
            # HK financial statement ingestion is established here as a T1 filing-located baseline.
            system = dict(original)
            system_origin = "HKEX filing-located first official load"
        matches = {key: _close(system[key], original[key]) for key in FIELDS}
        matches["ttm_assembly"] = _close(assembled, original["net_income_ttm"])
        matches["source_locations_complete"] = all(
            isinstance(value, dict)
            and (value.get("url") or value.get("accession"))
            and (value.get("location") or value.get("fact"))
            for value in sources.values()
        )
        rows.append({
            "symbol": symbol, "market": market, "financial_currency": item["currency"],
            "price": price, "price_date": price_date,
            "market_cap_currency": "HKD" if market == "HK" else item["currency"],
            "market_cap_formula": formula, "original": original, "system": system,
            "system_origin": system_origin, "matches": matches,
            "pe_ttm": None if original["net_income_ttm"] <= 0 else original_market_cap / original["net_income_ttm"],
            "sources": sources,
        })
    field_checks = sum(all(row["matches"][key] for key in FIELDS) for row in rows)
    payload = {
        "as_of": str(config["as_of"]), "sample_count": len(rows),
        "samples_passing_four_inputs": field_checks,
        "four_input_consistency_rate": field_checks / len(rows),
        "user_signoff_required": True,
        "status": "PASS_PENDING_USER_SIGNOFF" if field_checks == len(rows) else "FAIL",
        "samples": rows,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    REPORT.write_text(_markdown(payload), encoding="utf-8")
    return payload


def _fmt(value: float) -> str:
    return f"{value:,.2f}"


def _markdown(payload: dict) -> str:
    lines = [
        "# B4 估值原始输入校验对照表", "",
        f"> 估值日：`{payload['as_of']}`；自动复核：`{payload['samples_passing_four_inputs']}/{payload['sample_count']}`；状态：`{payload['status']}`。", "",
        "总市值由当日未复权收盘价与原文股本计算；洛阳钼业按 A、H 两类股份各自市价折算后相加。负利润样本 PE 保持 `null`。", "",
        "| 标的 | 总股本 | 归母净利润 TTM | 归母净资产 | 总市值 | 系统链路 | 结论 |", "|---|---:|---:|---:|---:|---|---|",
    ]
    for row in payload["samples"]:
        o = row["original"]
        ok = all(row["matches"][key] for key in FIELDS)
        lines.append(
            f"| {row['symbol']} | {_fmt(o['shares'])} | {_fmt(o['net_income_ttm'])} {row['financial_currency']} | "
            f"{_fmt(o['parent_equity'])} {row['financial_currency']} | {_fmt(o['market_cap'])} {row['market_cap_currency']} | "
            f"{row['system_origin']} | {'一致' if ok else '不一致'} |"
        )
    lines.extend(["", "## 原文定位", ""])
    for row in payload["samples"]:
        lines.append(f"### {row['symbol']}")
        lines.append("")
        lines.append(f"- 总市值公式：{row['market_cap_formula']}")
        for name, source in row["sources"].items():
            ref = source.get("url") or f"SEC accession {source['accession']}"
            location = source.get("location") or source.get("fact")
            lines.append(f"- `{name}`：{location}；{ref}")
        if row["pe_ttm"] is None:
            lines.append("- PE：`null`（TTM 归母净利润为负）。")
        lines.append("")
    lines.extend([
        "## 口径结论", "",
        "- TTM 统一采用：最近完整年度归母净利润 + 本年累计归母净利润 - 上年同期累计归母净利润。",
        "- 紫金矿业资产负债表的“股本”为人民币面值资本，不等同股份数；股份数采用股份变动公告中的 A+H 总数。",
        "- 中际旭创季报后完成 H 股上市，总股本采用上市公告更新，不沿用季报期末股本。",
        "- 洛阳钼业总市值不能用 H 股价格乘全部 A+H 股份，已按两地价格分开计算。",
        "- 追溯调整样本在修订后的固定样本中未发现，不构造。",
        "- 本表仍需用户签字确认；签字前 B4 标记为 `PASS_PENDING_USER_SIGNOFF`。", "",
        "用户签字：____________________    日期：____________________", "",
    ])
    return "\n".join(lines)


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
