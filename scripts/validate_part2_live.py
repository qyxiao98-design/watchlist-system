#!/usr/bin/env python3
"""Resumable live-source evidence collection for Part 2 acceptance B1-B3/B5-B6."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.ingest.adapters.official import (
    CninfoAdapter,
    CompanyIRAdapter,
    HkexNewsAdapter,
    SecEdgarAdapter,
)
from src.ingest.universe import UniverseBuilder


OUTPUT = Path("results/part2_live_validation.json")


def run() -> dict:
    config = yaml.safe_load(Path("config/sources.yaml").read_text(encoding="utf-8"))
    limits = config["rate_limits"]
    threshold = config["policies"]["blocked_after_zero_success_requests"]
    universe = UniverseBuilder().build().records
    state = _load()
    groups = {
        "hk": sorted(item.symbol for item in universe if item.market == "HK" and item.asset_type == "STOCK"),
        "us": sorted(item.symbol for item in universe if item.market == "US" and item.asset_type == "STOCK"),
        "cn": sorted(item.symbol for item in universe if item.market == "CN" and item.asset_type == "STOCK"),
    }
    hkex = HkexNewsAdapter(limits["hkexnews"], blocked_threshold=threshold)
    sec = SecEdgarAdapter(limits["sec_edgar"], blocked_threshold=threshold)
    cninfo = CninfoAdapter(limits["cninfo"], blocked_threshold=threshold)
    company_ir = CompanyIRAdapter(limits["company_ir"], blocked_threshold=threshold)
    jobs = [
        ("hk_actual", groups["hk"], hkex, "actual_disclosure_date", {}),
        ("hk_next", groups["hk"], hkex, "next_earnings_date", {}),
        ("us_actual", groups["us"], sec, "actual_disclosure_date", {}),
        ("cn_actual", groups["cn"], cninfo, "actual_disclosure_date", {"period": "2025年报"}),
        ("foreign_next", sorted(company_ir.config["issuers"]), company_ir, "next_earnings_date", {"timeout": 8}),
    ]
    for section, symbols, adapter, field, kwargs in jobs:
        bucket = state.setdefault(section, {})
        for index, symbol in enumerate(symbols, 1):
            if symbol in bucket:
                continue
            value = adapter.fetch([symbol], field, **kwargs).get(symbol)
            bucket[symbol] = {
                "value": value.to_record() if value else None,
                "failure": adapter.failures.get(symbol).value if symbol in adapter.failures else None,
                "error": adapter.last_error if value is None else None,
            }
            _save(state)
            print(f"{section} {index}/{len(symbols)} {symbol} {'OK' if value else 'NULL'}", flush=True)
    state["coverage"] = _coverage(state, groups, sorted(company_ir.config["issuers"]))
    _save(state)
    print(json.dumps(state["coverage"], ensure_ascii=False, indent=2), flush=True)
    return state


def _coverage(state: dict, groups: dict, foreign: list[str]) -> dict:
    def covered(section: str) -> int:
        return sum(item.get("value") is not None for item in state.get(section, {}).values())

    hk_next_covered = covered("hk_next")
    hk_url_covered = sum(
        bool((item.get("value") or {}).get("source_url"))
        for item in state.get("hk_next", {}).values() if item.get("value")
    )
    return {
        "B1_hk_next": {"covered": hk_next_covered, "denominator": len(groups["hk"]), "ratio": hk_next_covered / len(groups["hk"])},
        "B2_hk_source_url": {"covered": hk_url_covered, "denominator": hk_next_covered, "ratio": hk_url_covered / hk_next_covered if hk_next_covered else None},
        "B3_foreign_ir": {"covered": covered("foreign_next"), "denominator": len(foreign), "ratio": covered("foreign_next") / len(foreign)},
        "B5_us_actual": {"covered": covered("us_actual"), "denominator": len(groups["us"]), "ratio": covered("us_actual") / len(groups["us"])},
        "B6_cn_actual": {"covered": covered("cn_actual"), "denominator": len(groups["cn"]), "ratio": covered("cn_actual") / len(groups["cn"])},
        "supporting_hk_actual": {"covered": covered("hk_actual"), "denominator": len(groups["hk"]), "ratio": covered("hk_actual") / len(groups["hk"])},
    }


def _load() -> dict:
    if not OUTPUT.exists():
        return {}
    return json.loads(OUTPUT.read_text(encoding="utf-8"))


def _save(state: dict) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    run()
