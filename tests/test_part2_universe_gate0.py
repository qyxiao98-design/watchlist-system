from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.gates.gate0 import UniverseGate
from src.ingest.universe import UniverseBuildResult, UniverseBuilder, UniverseRecord
from src.ingest.warehouse import Warehouse


def record(symbol="AAPL"):
    return UniverseRecord(
        symbol=symbol,
        source_values=(symbol,),
        name="Apple",
        market="US",
        asset_type="STOCK",
        watchers=("SHEN",),
        source_files=("SHEN.xlsx",),
        yfinance_symbol=symbol,
        entity_identifier="SEC-CIK:0000320193",
        listing_start_date="1980-12-12",
    )


class FakeBuilder:
    def __init__(self, result):
        self.result = result

    def build(self):
        return self.result


def clean_build(*, conflicts=()):
    return UniverseBuildResult(
        records=[record()],
        file_summaries=[{
            "label": "SHEN", "path": "/tmp/SHEN.xlsx", "source_file": "SHEN.xlsx",
            "row_count": 1, "readable": True, "error": None,
        }],
        conflicts=list(conflicts),
    )


FIXTURE_INPUT_DIR = Path(__file__).parent / "fixtures"


def fixture_builder() -> UniverseBuilder:
    return UniverseBuilder(input_dir=FIXTURE_INPUT_DIR)


def test_input_directory_environment_variable_resolves_relative_files(monkeypatch):
    monkeypatch.setenv("WATCHLIST_INPUT_DIR", str(FIXTURE_INPUT_DIR))
    builder = UniverseBuilder()

    assert builder.input_dir == FIXTURE_INPUT_DIR.resolve()
    assert all(item["readable"] for item in builder.build().file_summaries)


def test_synthetic_excel_inputs_cover_supported_symbol_formats():
    result = fixture_builder().build()
    records = {item.symbol: item for item in result.records}

    assert len(result.records) == 19
    assert result.asset_type_counts == {"ETF": 2, "FUTURES": 1, "INDEX": 2, "STOCK": 14}
    assert records["MSFT"].source_values == ("MSFT.O",)
    assert records["0700.HK"].source_values == ("700",)
    assert records["000001.SH"].asset_type == "INDEX"
    assert records["LC.GFE"].asset_type == "FUTURES"
    assert records["513120.SH"].asset_type == "ETF"
    assert records["SQQQ"].asset_type == "ETF"
    assert [(item["watcher"], item["symbol"]) for item in result.duplicates] == [("WU", "SQQQ")]
    assert records["OVERLAP"].watcher_label == "AUG / SHEN / WU"
    assert records["0100.HK"].watchers == ("AUG",)
    assert len(result.imported_valuation_snapshots) == 5
    loss = next(item for item in result.imported_valuation_snapshots if item.symbol == "0100.HK")
    assert loss.pe_ttm is None
    assert loss.financial_basis == "Yahoo TTM口径"
    assert "亏损" in loss.remark
    assert all(item["readable"] for item in result.file_summaries)


@pytest.mark.live
def test_live_actual_excel_union_matches_approved_baseline():
    result = UniverseBuilder().build()
    unreadable = [item for item in result.file_summaries if not item["readable"]]
    if unreadable:
        pytest.skip(
            "Private watchlist inputs unavailable; set WATCHLIST_INPUT_DIR. "
            + "; ".join(f"{item['label']}: {item['error']}" for item in unreadable)
        )
    assert len(result.records) == 194
    assert result.asset_type_counts == {"ETF": 6, "FUTURES": 1, "INDEX": 5, "STOCK": 182}
    assert {item["symbol"] for item in result.conflicts} == {"300209.SZ", "PLTR"}
    records = {item.symbol: item for item in result.records}
    assert "LAZR" not in records
    assert records["HARD"].asset_type == "ETF"
    assert [(item["watcher"], item["symbol"]) for item in result.duplicates] == [("WU", "SIRI")]
    overlaps = {item.symbol: item.watcher_label for item in result.records if len(item.watchers) > 1}
    assert overlaps == {
        "0700.HK": "AUG / SHEN", "9988.HK": "AUG / SHEN",
        "300308.SZ": "AUG / SHEN", "300750.SZ": "AUG / SHEN",
        "AAPL": "AUG / SHEN", "GOOGL": "AUG / SHEN", "MSFT": "AUG / SHEN",
        "TSLA": "AUG / SHEN", "MU": "AUG / WU", "PLTR": "AUG / WU",
        "1086.HK": "SHEN / WU", "6996.HK": "SHEN / WU", "COIN": "SHEN / WU",
    }


def test_missing_input_files_are_reported_explicitly(tmp_path):
    result = UniverseBuilder(input_dir=tmp_path).build()

    assert result.records == []
    assert len(result.file_summaries) == 3
    assert all(not item["readable"] for item in result.file_summaries)
    assert all("FileNotFoundError" in item["error"] for item in result.file_summaries)


def test_gate0_run_has_six_sections_and_never_writes(tmp_path):
    warehouse = Warehouse(tmp_path / "data")
    gate = UniverseGate(
        builder=FakeBuilder(clean_build()), warehouse=warehouse,
        report_root=tmp_path / "gates",
    )
    result = gate.run(executed_at=datetime(2026, 8, 15, tzinfo=timezone.utc))
    assert result.awaiting_human
    assert not result.may_proceed
    assert warehouse.active_symbols() == []
    preview = gate._load_preview(result.report_id)
    assert set(preview["sections"]) == {
        "A_summary", "B_additions", "C_removals", "D_new_conflicts",
        "E_inferred_visual_confirmation", "F_automatic_actions",
    }


def test_gate0_confirm_is_the_only_write_path(tmp_path):
    warehouse = Warehouse(tmp_path / "data")
    gate = UniverseGate(
        builder=FakeBuilder(clean_build()), warehouse=warehouse,
        report_root=tmp_path / "gates",
    )
    result = gate.run(executed_at=datetime(2026, 8, 15, tzinfo=timezone.utc))
    confirmed = gate.confirm(
        result.report_id, confirmed_by="QY",
        confirmed_at=datetime(2026, 8, 15, 1, tzinfo=timezone.utc),
    )
    assert confirmed.may_proceed
    assert [item["symbol"] for item in warehouse.active_symbols()] == ["AAPL"]


def test_gate0_conflict_remains_blocked_even_after_confirmation(tmp_path):
    warehouse = Warehouse(tmp_path / "data")
    conflict = {"symbol": "LAZR", "watcher": "WU", "excel_name": "LUMINAR TECH"}
    gate = UniverseGate(
        builder=FakeBuilder(clean_build(conflicts=[conflict])), warehouse=warehouse,
        report_root=tmp_path / "gates",
    )
    result = gate.run(executed_at=datetime(2026, 8, 15, tzinfo=timezone.utc))
    confirmed = gate.confirm(
        result.report_id, confirmed_by="QY",
        confirmed_at=datetime(2026, 8, 15, 1, tzinfo=timezone.utc),
    )
    assert not confirmed.may_proceed
    assert warehouse.active_symbols() == []


def test_human_decided_aliases_and_archived_items_stay_visible():
    result = fixture_builder().build()
    assert result.inferred_items == []
    records = {item.symbol: item for item in result.records}
    assert records["ET"].resolution_type == "HUMAN_DECIDED"
    assert records["LCID"].resolution_type == "HUMAN_DECIDED"
    archived = {item["symbol"]: item for item in result.archived_hits}
    assert set(archived) == {"A26083.SZ", "LAZR"}
    assert "曾于 2026-08-15 被移出" in archived["A26083.SZ"]["warning"]
    assert "曾于 2026-08-16 被移出" in archived["LAZR"]["warning"]


def test_confirmed_dual_listings_share_entity_but_keep_two_symbols():
    result = fixture_builder().build()
    records = {item.symbol: item for item in result.records}
    assert records["603993.SH"].entity_id == records["3993.HK"].entity_id == "CMOC"
    assert records["2026.HK"].entity_id == records["PONY"].entity_id == "PONY_AI"
