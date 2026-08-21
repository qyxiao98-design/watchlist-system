# Local Scripts

This directory is reserved for deterministic local maintenance jobs and repository tooling. Scripts must not invoke an AI service. Scheduling uses macOS `launchd`, never an AI agent.

Part 3 r2 commands:

- `backfill_aug_incremental.py` selects only stocks whose watcher tuple is exactly `AUG`; it cannot refetch SHEN/WU overlaps.
- `validate_ranking_pools.py` reports both market totals and market-by-template C1 samples.
- `compare_aug_valuation.py` compares the independent AUG T3 snapshot with self-built facts when both exist.
- `validate_part3.py` builds PIT time-series and threshold-method ledgers from locally available data.
