#!/usr/bin/env python3
"""Idempotent post-close incremental market and disclosure ingestion."""

from __future__ import annotations

import csv
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.ingest.router import Router
from src.ingest.warehouse import Warehouse
from src.core.calendar import CalendarDateFact, CalendarDateType
from src.core.value import Tier


def run() -> dict[str, object]:
    started = datetime.now(timezone.utc)
    warehouse = Warehouse()
    router = Router()
    rows = warehouse.active_symbols()
    data_status = {row["symbol"]: row.get("data_status") for row in rows}
    successes = failures = 0
    for market in ("CN", "HK", "US", "INDEX", "FUTURE"):
        symbols = [row["symbol"] for row in rows if row["market"] == market]
        if not symbols:
            continue
        current = router.fetch(market, "current_price", symbols)
        daily = router.fetch(market, "daily_bars", symbols)
        for symbol in symbols:
            value = daily.get(symbol) or current.get(symbol)
            if value is None:
                failures += 1
                continue
            warehouse.append_price_row(
                market, symbol, value.as_of,
                {"close_raw": value, "close_qfq": value},
            )
            successes += 1
        if market not in {"CN", "HK", "US"}:
            continue
        disclosure = router.fetch(market, "disclosure_date", symbols)
        for symbol, value in disclosure.items():
            if value is not None:
                warehouse.persist_value(symbol, "actual_disclosure_date", value)
                if data_status.get(symbol) == "PENDING_BACKFILL":
                    warehouse.mark_data_status(
                        symbol,
                        "DATA_AVAILABLE",
                        reason=None,
                        updated_at=datetime.now(timezone.utc),
                    )
        if market == "HK":
            hkex = router.adapters["hkexnews"]
            for row in [item for item in rows if item["market"] == "HK" and item["asset_type"] == "STOCK"]:
                symbol = row["symbol"]
                captured = hkex.capture_board_notice(symbol)
                if not captured:
                    continue
                ingested_at = datetime.now(timezone.utc)
                warehouse.record_disclosure_capture(
                    symbol, "next_earnings", captured["source_url"],
                    captured["published_at"], ingested_at,
                    status=captured["parse_status"],
                )
                if captured["event_date"]:
                    warehouse.persist_calendar_fact(symbol, "next_earnings", CalendarDateFact(
                        captured["event_date"], CalendarDateType.ACTUAL, "hkexnews", Tier.T1,
                        ingested_at, "calendar.board_meeting.v1",
                        source_url=captured["source_url"],
                        announcement_published_at=captured["published_at"],
                    ))
        if market == "US":
            foreign = yaml.safe_load(
                Path("config/foreign_issuer_ir.yaml").read_text(encoding="utf-8")
            )["issuers"]
            sec = router.adapters["sec_edgar"]
            for symbol in sorted(set(symbols) & set(foreign)):
                try:
                    latest = sec.earnings_disclosures(symbol, limit=5)[0]
                    estimate = sec.estimate_next_earnings(symbol, today=date.today())
                except Exception:
                    continue
                warehouse.persist_calendar_fact(symbol, "earnings_disclosure", latest)
                warehouse.supersede_estimate_before(
                    symbol, "next_earnings", latest.event_date, archived_at=latest.fetched,
                )
                warehouse.persist_calendar_fact(symbol, "next_earnings", estimate)
        for financial_field in ("net_income", "revenue", "equity", "shares"):
            financials = router.fetch(
                market, "financial_statements", symbols,
                adapter_field=financial_field,
            )
            for symbol, value in financials.items():
                if value is None:
                    continue
                warehouse.persist_value(symbol, financial_field, value)
                warehouse.persist_data_version(
                    symbol, financial_field, value,
                    report_period=value.as_of,
                    source_release=f"{value.source}:{value.fetched.isoformat()}",
                    is_revision=False,
                )
    warehouse.refresh_duckdb()
    completed = datetime.now(timezone.utc)
    result = {
        "started_at": started.isoformat(), "completed_at": completed.isoformat(),
        "symbols": len(rows), "price_successes": successes, "price_failures": failures,
    }
    _append_csv(Path("results/daily_runs.csv"), result)
    return result


def _append_csv(path: Path, row: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    exists = path.exists()
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(row))
        if not exists:
            writer.writeheader()
        writer.writerow(row)


if __name__ == "__main__":
    print(run())
