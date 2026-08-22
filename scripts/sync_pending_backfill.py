#!/usr/bin/env python3
"""Mark the explicit AkShare-limited A-share gap without removing symbols."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ingest.warehouse import Warehouse


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--coverage",
        type=Path,
        default=ROOT / "data/part3_r2/coverage.csv",
    )
    args = parser.parse_args()
    frame = pd.read_csv(args.coverage)
    pending = sorted(
        frame.loc[
            (frame["market"] == "CN")
            & (frame["failure_class"] == "DATA_UNAVAILABLE")
            & frame["error"].astype(str).str.contains("disclosure unavailable"),
            "ticker",
        ].astype(str).unique()
    )
    if len(pending) != 24:
        raise RuntimeError(
            f"expected the approved 24-symbol AkShare gap, found {len(pending)}"
        )
    warehouse = Warehouse()
    active = {row["symbol"] for row in warehouse.active_symbols()}
    missing = sorted(set(pending) - active)
    if missing:
        raise RuntimeError(f"pending symbols absent from active universe: {missing}")
    updated_at = datetime.now(timezone.utc)
    for symbol in pending:
        warehouse.mark_data_status(
            symbol,
            "PENDING_BACKFILL",
            reason="akshare_rate_limited",
            updated_at=updated_at,
        )
    print(json.dumps({
        "data_status": "PENDING_BACKFILL",
        "reason": "akshare_rate_limited",
        "updated_at": updated_at.isoformat(),
        "count": len(pending),
        "symbols": pending,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
