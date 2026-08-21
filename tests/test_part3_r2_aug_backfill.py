from pathlib import Path

import pandas as pd

from src.ingest.aug_backfill import IncrementalAugCollector, select_aug_only
from src.ingest.universe import UniverseBuilder


FIXTURE_INPUT_DIR = Path(__file__).parent / "fixtures"


def test_incremental_target_selection_excludes_every_existing_watcher_overlap():
    result = UniverseBuilder(input_dir=FIXTURE_INPUT_DIR).build()

    targets = select_aug_only(result.records)

    assert [item.symbol for item in targets] == [
        "300308.SZ", "688498.SH", "0100.HK", "AAPL",
    ]
    assert "OVERLAP" not in {item.symbol for item in targets}


def test_global_selfbuilt_valuation_uses_trailing_values_not_aug_snapshot(tmp_path):
    collector = IncrementalAugCollector(tmp_path)
    record = next(
        item for item in UniverseBuilder(input_dir=FIXTURE_INPUT_DIR).build().records
        if item.symbol == "AAPL"
    )
    history = pd.DataFrame({"close_raw": [10.0]})
    components = pd.DataFrame([
        {"field": "trailingNetIncome", "as_of_date": "2026-06-30", "currency": "USD", "value": 20.0},
        {"field": "trailingTotalRevenue", "as_of_date": "2026-06-30", "currency": "USD", "value": 100.0},
        {"field": "quarterlyStockholdersEquity", "as_of_date": "2026-06-30", "currency": "USD", "value": 50.0},
        {"field": "quarterlyOrdinarySharesNumber", "as_of_date": "2026-06-30", "currency": None, "value": 10.0},
    ])

    result = collector.build_global_valuation(record, history, "USD", components)

    assert result["market_cap_selfbuilt"] == 100.0
    assert result["pe_ttm_selfbuilt"] == 5.0
    assert result["pb_selfbuilt"] == 2.0
    assert result["ps_ttm_selfbuilt"] == 1.0
    assert result["method"] == "selfbuilt.trailing_income_revenue.latest_equity_shares.v1"
