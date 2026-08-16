#!/usr/bin/env python3
"""Resumable live validation for the corrected Part 2 B1/B3 definitions."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.calendar import CalendarDateFact, CalendarDateType
from src.ingest.adapters.official import HkexNewsAdapter, SecEdgarAdapter
from src.ingest.universe import UniverseBuilder
from src.ingest.warehouse import Warehouse


OUTPUT = Path("results/part2_v21_validation.json")
POLICIES = yaml.safe_load(Path("config/sources.yaml").read_text(encoding="utf-8"))["rate_limits"]


def run(section: str = "all", *, refresh: bool = False) -> dict:
    state = _load()
    build = UniverseBuilder().build()
    hk_stocks = [item.symbol for item in build.records if item.market == "HK" and item.asset_type == "STOCK"]
    foreign = list(yaml.safe_load(Path("config/foreign_issuer_ir.yaml").read_text(encoding="utf-8"))["issuers"])
    warehouse = Warehouse()
    if refresh and section in {"all", "b1"}:
        state.pop("B1a_actual_disclosure", None)
        state.pop("B1b_board_notice_capture", None)
    if refresh and section in {"all", "b3"}:
        state.pop("B3_foreign_issuers", None)
    if section in {"all", "b1"}:
        _run_b1(state, hk_stocks, warehouse)
    if section in {"all", "b3"}:
        _run_b3(state, foreign, warehouse)
    state["coverage"] = _coverage(state, hk_stocks, foreign)
    state["generated_at"] = datetime.now(timezone.utc).isoformat()
    _save(state)
    return state


def _run_b1(state: dict, hk_stocks: list[str], warehouse: Warehouse) -> None:
    adapter = HkexNewsAdapter(POLICIES["hkexnews"])
    actual_bucket = state.setdefault("B1a_actual_disclosure", {})
    for index, symbol in enumerate(hk_stocks, 1):
        if symbol in actual_bucket and actual_bucket[symbol].get("value") is not None:
            continue
        try:
            value = adapter.fetch_one(symbol, "actual_disclosure_date", today=date.today())
            record = {"value": value.to_record(), "failure": None, "error": None}
        except Exception as exc:
            record = {
                "value": None, "failure": "DATA_UNAVAILABLE",
                "error": f"{type(exc).__name__}: {exc}",
            }
        actual_bucket[symbol] = record
        _save(state)
        print(f"B1a {index}/{len(hk_stocks)} {symbol} {'OK' if record['value'] else 'NULL'}", flush=True)
    bucket = state.setdefault("B1b_board_notice_capture", {})
    for index, symbol in enumerate(hk_stocks, 1):
        if symbol in bucket and bucket[symbol].get("notice_candidate") is not None:
            continue
        fetched = datetime.now(timezone.utc)
        try:
            captured = adapter.capture_board_notice(symbol, today=date.today())
            if captured:
                record = {
                    "notice_candidate": True,
                    "source_url": captured["source_url"],
                    "published_at": captured["published_at"].isoformat(),
                    "event_date": captured["event_date"].isoformat() if captured["event_date"] else None,
                    "attachment_type": captured["file_type"],
                    "parse_status": captured["parse_status"],
                    "failure": "DATA_UNAVAILABLE" if captured["event_date"] is None else None,
                    "error": captured.get("error"),
                    "captured_at": fetched.isoformat(),
                }
                warehouse.record_disclosure_capture(
                    symbol, "next_earnings", captured["source_url"],
                    captured["published_at"], fetched,
                    status=captured["parse_status"],
                )
                if captured["event_date"]:
                    warehouse.persist_calendar_fact(symbol, "next_earnings", CalendarDateFact(
                        captured["event_date"], CalendarDateType.ACTUAL, "hkexnews",
                        adapter.tier, fetched, "calendar.board_meeting.v1",
                        source_url=captured["source_url"],
                        announcement_published_at=captured["published_at"],
                    ))
            else:
                record = {"notice_candidate": False, "captured_at": fetched.isoformat()}
        except Exception as exc:
            record = {
                "notice_candidate": None, "captured_at": fetched.isoformat(),
                "failure": "DATA_UNAVAILABLE", "error": f"{type(exc).__name__}: {exc}",
            }
        bucket[symbol] = record
        _save(state)
        print(f"B1 {index}/{len(hk_stocks)} {symbol} {record.get('parse_status') or record.get('notice_candidate')}", flush=True)


def _run_b3(state: dict, foreign: list[str], warehouse: Warehouse) -> None:
    adapter = SecEdgarAdapter(POLICIES["sec_edgar"], contact_email="qyxiao98@163.com")
    bucket = state.setdefault("B3_foreign_issuers", {})
    for index, symbol in enumerate(foreign, 1):
        if symbol in bucket and "failure" not in bucket[symbol]:
            continue
        try:
            actuals = adapter.earnings_disclosures(symbol, limit=5)
            estimate = adapter.estimate_next_earnings(symbol, today=date.today())
            latest = actuals[0]
            warehouse.persist_calendar_fact(symbol, "earnings_disclosure", latest)
            warehouse.supersede_estimate_before(
                symbol, "next_earnings", latest.event_date, archived_at=latest.fetched
            )
            warehouse.persist_calendar_fact(symbol, "next_earnings", estimate)
            record = {
                "actual_disclosures": [
                    {"date": item.event_date.isoformat(), "source_url": item.source_url, "method": item.method}
                    for item in actuals
                ],
                "next_actual": None,
                "next_estimated": {
                    "date": estimate.event_date.isoformat(),
                    "date_type": estimate.date_type.value,
                    "rationale": estimate.rationale,
                    "method": estimate.method,
                    "source_url": estimate.source_url,
                    "calculation_eligible": False,
                },
            }
        except Exception as exc:
            record = {"failure": "DATA_UNAVAILABLE", "error": f"{type(exc).__name__}: {exc}"}
        bucket[symbol] = record
        _save(state)
        print(f"B3 {index}/{len(foreign)} {symbol} {'OK' if 'actual_disclosures' in record else 'NULL'}", flush=True)


def _coverage(state: dict, hk_stocks: list[str], foreign: list[str]) -> dict:
    b1a = state.get("B1a_actual_disclosure", {})
    b1a_covered = sum((item.get("value") is not None) for item in b1a.values())
    b1b = state.get("B1b_board_notice_capture", {})
    candidates = [item for item in b1b.values() if item.get("notice_candidate") is True]
    captured = [item for item in candidates if item.get("source_url")]
    latency = []
    for item in captured:
        published = datetime.fromisoformat(item["published_at"])
        fetched = datetime.fromisoformat(item["captured_at"])
        latency.append((fetched - published).total_seconds() / 3600)
    b3 = state.get("B3_foreign_issuers", {})
    actual = sum(bool(item.get("actual_disclosures")) for item in b3.values())
    next_dates = sum(bool(item.get("next_actual") or item.get("next_estimated")) for item in b3.values())
    estimated = [item["next_estimated"] for item in b3.values() if item.get("next_estimated")]
    return {
        "B1a": {"covered": b1a_covered, "denominator": len(hk_stocks), "ratio": b1a_covered / len(hk_stocks), "threshold": 0.95},
        "B1b": {"captured": len(captured), "notice_candidates": len(candidates), "ratio": len(captured) / len(candidates) if candidates else None, "threshold": 1.0},
        "B1c": {"observations": len(latency), "within_24h": sum(value <= 24 for value in latency), "max_latency_hours": max(latency) if latency else None, "measurement_phase": "baseline_backfill; continuous SLA starts with next daily run", "continuous_non_blocking": True},
        "B3a": {"covered": actual, "denominator": len(foreign), "ratio": actual / len(foreign), "threshold": 0.90},
        "B3b": {"covered": next_dates, "denominator": len(foreign), "ratio": next_dates / len(foreign), "threshold": 0.90},
        "B3c": {
            "estimated_count": len(estimated),
            "with_rationale_and_excluded_from_calculation": sum(bool(item.get("rationale")) and item.get("calculation_eligible") is False for item in estimated),
            "ratio": (sum(bool(item.get("rationale")) and item.get("calculation_eligible") is False for item in estimated) / len(estimated)) if estimated else None,
            "threshold": 1.0,
        },
    }


def _load() -> dict:
    return json.loads(OUTPUT.read_text(encoding="utf-8")) if OUTPUT.exists() else {}


def _save(payload: dict) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("section", nargs="?", choices=("all", "b1", "b3"), default="all")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    print(json.dumps(run(args.section, refresh=args.refresh)["coverage"], ensure_ascii=False, indent=2))
