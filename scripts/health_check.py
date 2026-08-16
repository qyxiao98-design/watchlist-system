#!/usr/bin/env python3
"""Daily five-symbol source health probe with an 85% Yahoo chart alarm."""

from __future__ import annotations

import csv
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.ingest.adapters import build_adapters


US_PROBES = ("AAPL", "AMZN", "GOOGL", "MSFT", "NVDA")
HK_PROBES = ("0388.HK", "0700.HK", "1093.HK", "9988.HK", "9992.HK")
CN_PROBES = ("002466.SZ", "300308.SZ", "600030.SH", "601899.SH", "688981.SH")
IR_PROBES = ("BNTX", "NVO", "NXPI", "STM", "UMC")


def run() -> list[dict[str, object]]:
    adapters = build_adapters()
    rows: list[dict[str, object]] = []
    for source_id, adapter in adapters.items():
        symbols = _symbols_for(source_id)
        if not symbols:
            continue
        field = "current_price"
        if source_id == "yahoo_fundamentals_timeseries":
            field = "net_income"
        elif source_id == "finnhub":
            field = "next_earnings_date"
        elif source_id in {"sec_edgar", "hkexnews", "cninfo", "company_ir", "company_disclosure", "finnhub"}:
            field = "disclosure_date"
        result = adapter.fetch(symbols, field)
        successes = sum(value is not None for value in result.values())
        rate = successes / len(symbols)
        rows.append({
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "source": source_id, "symbols": len(symbols), "successes": successes,
            "success_rate": round(rate, 4),
            "alert": "YAHOO_CHART_BELOW_85_PERCENT" if source_id == "yahoo_chart" and rate < 0.85 else "",
        })
    _append_rows(Path("results/health_checks.csv"), rows)
    return rows


def _symbols_for(source_id: str) -> list[str]:
    if source_id in {"mootdx", "akshare_sina", "cninfo"}:
        return list(CN_PROBES)
    if source_id == "akshare":
        return list(CN_PROBES)
    if source_id == "akshare_sina_hk" or source_id == "hkexnews":
        return list(HK_PROBES)
    if source_id in {"company_ir", "company_disclosure"}:
        return list(IR_PROBES)
    return list(US_PROBES)


def _append_rows(path: Path, rows: list[dict[str, object]]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    exists = path.exists()
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        if not exists:
            writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    for item in run():
        print(item)
