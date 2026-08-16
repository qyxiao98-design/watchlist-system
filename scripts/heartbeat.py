#!/usr/bin/env python3
"""Print and persist the daily operating heartbeat summary."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path


def run() -> str:
    daily = _last_row(Path("results/daily_runs.csv"))
    health = _last_rows_by_source(Path("results/health_checks.csv"))
    summary = (
        f"{datetime.now(timezone.utc).isoformat()} | daily="
        f"{daily.get('price_successes', 'NA')}/{daily.get('symbols', 'NA')} | "
        f"sources={len(health)} | alerts={sum(bool(row.get('alert')) for row in health.values())}"
    )
    target = Path("results/heartbeat.log")
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(summary + "\n")
    return summary


def _last_row(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return rows[-1] if rows else {}


def _last_rows_by_source(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    return {row["source"]: row for row in rows}


if __name__ == "__main__":
    print(run())
