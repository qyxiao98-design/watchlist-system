#!/usr/bin/env python3
"""Reproduce local C1 fallback coverage from accepted Part 2 facts."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.derive.ranking_pool import configured_pool_selections, load_ranking_pool_config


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


def build_c1_snapshot(root: Path | str = ROOT) -> dict[str, Any]:
    root = Path(root)
    config = load_ranking_pool_config(root / "config/ranking_pools.yaml")
    selections = configured_pool_selections(config)
    output: dict[str, Any] = {
        "config_version": config["config_version"],
        "markets": {},
    }
    for market, selection in selections.items():
        frame = pd.read_csv(root / selection.source_artifact)
        if "market" in frame.columns:
            frame = frame.loc[frame["market"] == market]
        columns = METRIC_COLUMNS[market]
        missing = [column for column in columns.values() if column not in frame.columns]
        if missing:
            raise ValueError(f"{market} source artifact missing columns: {missing}")
        output["markets"][market] = {
            "selected_level": selection.level.value,
            "pool_name": selection.name,
            "rows": int(len(frame)),
            "coverage": {
                metric: int(frame[column].notna().sum())
                for metric, column in columns.items()
            },
            "source_artifact": selection.source_artifact,
        }
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    payload = build_c1_snapshot()
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
