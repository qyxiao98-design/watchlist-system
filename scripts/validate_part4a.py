#!/usr/bin/env python3
"""Offline Part 4A G1 replay against preserved Finnhub response payloads."""

from __future__ import annotations

import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.core.value import Tier, Value
from src.earnings.beat_engine import BeatEngine, BeatLabel, MetricObservation


CACHE = ROOT / "phase0_zero_cost/cache_v21/finnhub/earnings"
OUTPUT = ROOT / "docs/阶段验收/part-4a-g1-finnhub.json"
SAMPLE = ("AAPL", "AMZN", "AVGO", "BMNR", "COIN", "CRCL", "MSFT", "MU", "NVDA", "META")


def _value(number: float, *, as_of: date, source: str) -> Value:
    return Value(
        number,
        source,
        Tier.T3,
        as_of,
        datetime.now(timezone.utc),
        "earnings.finnhub_offline_replay.v1",
        unit="EPS",
    )


def _label(number: float) -> BeatLabel:
    if number > 0:
        return BeatLabel.BEAT
    if number < 0:
        return BeatLabel.MISS
    return BeatLabel.IN_LINE


def main() -> int:
    engine = BeatEngine(ROOT / "config/earnings.yaml")
    rows = []
    for ticker in SAMPLE:
        payload = json.loads((CACHE / f"{ticker}.json").read_text(encoding="utf-8"))
        comparable = [
            item for item in payload
            if item.get("actual") is not None and item.get("estimate") is not None
        ]
        if not comparable:
            rows.append({"ticker": ticker, "status": "NOT_TESTED", "reason": "no comparable row"})
            continue
        source_row = comparable[0]
        period = date.fromisoformat(source_row["period"])
        result = engine.assess(
            ticker=ticker,
            market="US",
            report_period=period,
            disclosure_date=period,
            used_on=period,
            observations={
                "profit": MetricObservation(
                    actual=_value(float(source_row["actual"]), as_of=period, source="finnhub_actual"),
                    consensus=_value(float(source_row["estimate"]), as_of=period, source="finnhub_consensus"),
                )
            },
        )
        metric = result.metrics["profit"]
        finnhub_surprise = float(source_row["surprisePercent"])
        computed_surprise = metric.surprise_pct.value
        label_match = metric.label is _label(finnhub_surprise)
        surprise_match = (
            computed_surprise is not None
            and abs(computed_surprise - finnhub_surprise) <= 0.01
        )
        rows.append({
            "ticker": ticker,
            "period": period.isoformat(),
            "actual": source_row["actual"],
            "estimate": source_row["estimate"],
            "finnhub_surprise_percent": finnhub_surprise,
            "computed_surprise_percent": round(computed_surprise, 4) if computed_surprise is not None else None,
            "finnhub_label": _label(finnhub_surprise).value,
            "computed_label": metric.label.value if metric.label else None,
            "surprise_match": surprise_match,
            "label_match": label_match,
            "status": "PASS" if surprise_match and label_match else "FAIL",
        })
    passed = sum(row.get("status") == "PASS" for row in rows)
    result = {
        "validation": "P4A-G1",
        "scope": "offline arithmetic replay; not a PIT source-availability validation",
        "source": "preserved Finnhub stock/earnings payloads",
        "sample_size": len(SAMPLE),
        "passed": passed,
        "pass_rate": passed / len(SAMPLE),
        "rows": rows,
    }
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if passed == len(SAMPLE) else 1


if __name__ == "__main__":
    raise SystemExit(main())
