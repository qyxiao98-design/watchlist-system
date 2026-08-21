#!/usr/bin/env python3
"""Backfill only AUG-exclusive stocks without touching the accepted baseline."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ingest.aug_backfill import IncrementalAugCollector, select_aug_only
from src.ingest.universe import UniverseBuilder


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path)
    parser.add_argument("--aug-file", type=Path)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "data/part3_r2")
    parser.add_argument("--list-only", action="store_true")
    args = parser.parse_args()
    if args.aug_file:
        os.environ["WATCHLIST_AUG_FILE"] = str(args.aug_file)
    universe = UniverseBuilder(
        input_dir=args.input_dir,
        file_overrides={"AUG": args.aug_file} if args.aug_file else None,
    ).build()
    unreadable = [item for item in universe.file_summaries if not item["readable"]]
    if unreadable:
        raise SystemExit(f"universe inputs unreadable: {unreadable}")
    targets = select_aug_only(universe.records)
    print(f"AUG-only stock targets: {len(targets)}")
    print(" ".join(item.symbol for item in targets))
    if args.list_only:
        return 0
    IncrementalAugCollector(args.output_dir).run(universe.records)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
