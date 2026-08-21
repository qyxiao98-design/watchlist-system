from pathlib import Path
from datetime import date, datetime, timezone

import pandas as pd

from src.core.value import Tier, Value
from src.ingest.aug_backfill import IncrementalAugCollector, select_aug_only
from src.ingest.universe import UniverseBuilder


FIXTURE_INPUT_DIR = Path(__file__).parent / "fixtures"


class OfficialFactRouter:
    def fetch(self, market, field, symbols, *, adapter_field):
        dates = {
            "equity_begin": date(2025, 6, 30),
            "equity": date(2026, 6, 30),
        }
        values = {
            "net_income": 20.0, "revenue": 100.0,
            "equity_begin": 30.0, "equity": 50.0, "shares": 10.0,
            "operating_cash_flow": 25.0, "capital_expenditure": 5.0,
        }
        value = Value(
            values[adapter_field], "sec_edgar", Tier.T1,
            dates.get(adapter_field, date(2026, 6, 30)),
            datetime(2026, 8, 20, tzinfo=timezone.utc),
            f"financial.{adapter_field}.test.v1", currency="USD",
        )
        return {symbols[0]: value}


class PartialFactRouter:
    def fetch(self, market, field, symbols, *, adapter_field):
        value = Value(
            1.0, "yahoo_fundamentals_timeseries", Tier.T3,
            date(2026, 6, 30), datetime(2026, 8, 20, tzinfo=timezone.utc),
            f"financial.{adapter_field}.test.v1", currency="USD",
        )
        return {symbols[0]: value}


class HkexNoticeAdapter:
    def actual_results_notices(self, symbol):
        assert symbol == "2252.HK"
        return [{
            "DATE_TIME": "2026/08/12 06:00",
            "LONG_TEXT": "INTERIM RESULTS ANNOUNCEMENT",
            "FILE_LINK": "/listedco/listconews/sehk/2026/0812/example.pdf",
        }]


class HkexManifestRouter:
    adapters = {"hkexnews": HkexNoticeAdapter()}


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
        {"field": "quarterlyStockholdersEquity", "as_of_date": "2025-06-30", "currency": "USD", "value": 30.0},
        {"field": "quarterlyStockholdersEquity", "as_of_date": "2026-06-30", "currency": "USD", "value": 50.0},
        {"field": "quarterlyOrdinarySharesNumber", "as_of_date": "2026-06-30", "currency": None, "value": 10.0},
    ])

    result = collector.build_global_valuation(record, history, "USD", components)

    assert result["market_cap_selfbuilt"] == 100.0
    assert result["pe_ttm_selfbuilt"] == 5.0
    assert result["pb_selfbuilt"] == 2.0
    assert result["ps_ttm_selfbuilt"] == 1.0
    assert result["roe_average_equity"] == 40.0
    assert result["roe_selfbuilt"] == 0.5
    assert result["financial_statement_tier"] == "T3-partial"
    assert result["method"] == "selfbuilt.trailing_income_revenue.average_equity_shares.v2"


def test_global_roe_is_null_when_beginning_equity_is_unavailable(tmp_path):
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

    assert result["pb_selfbuilt"] == 2.0
    assert result["roe_beginning_equity"] is None
    assert result["roe_average_equity"] is None
    assert result["roe_selfbuilt"] is None


def test_us_backfill_prefers_sec_companyfacts_for_all_statement_groups(tmp_path):
    collector = IncrementalAugCollector(tmp_path)
    collector.router = OfficialFactRouter()

    statements, components = collector.fetch_us_statements("AAPL")

    assert all(collector._statement_coverage_eligible(frame) for frame in statements.values())
    assert set(pd.concat(statements.values())["tier"]) == {"T1"}
    assert set(components["source"]) == {"sec_edgar"}


def test_us_router_fallback_cannot_be_mislabeled_as_companyfacts(tmp_path):
    collector = IncrementalAugCollector(tmp_path)
    collector.router = PartialFactRouter()

    statements, _ = collector.fetch_us_statements("AAPL")

    assert all(frame.empty for frame in statements.values())


def test_yahoo_value_is_explicitly_labeled_partial(tmp_path):
    collector = IncrementalAugCollector(tmp_path)
    value = Value(
        1.0, "yahoo_fundamentals_timeseries", Tier.T3,
        date(2026, 6, 30), datetime(2026, 8, 20, tzinfo=timezone.utc),
        "financial.net_income.test.v1", currency="USD",
    )

    frame = collector._fact_frame({"annualNetIncome": value})

    assert frame.iloc[0]["capability"] == "T3-partial"
    assert collector._statement_coverage_eligible(frame) is False


def test_hk_backfill_locates_official_filing_before_partial_fallback(tmp_path):
    collector = IncrementalAugCollector(tmp_path)
    collector.router = HkexManifestRouter()

    manifest = collector.fetch_hk_filing_manifest("2252.HK")

    assert manifest["tier"] == "T1"
    assert manifest["parse_status"] == "LOCATED_NOT_PARSED"
    assert manifest["source_url"].endswith("/2026/0812/example.pdf")


def test_partial_yahoo_rows_do_not_count_as_complete_three_statements(tmp_path):
    collector = IncrementalAugCollector(tmp_path)
    partial = pd.DataFrame([{"value": 1.0, "capability": "T3-partial"}])
    official = pd.DataFrame([{"value": 1.0, "capability": "companyfacts_xbrl"}])
    mixed = pd.concat([official, partial], ignore_index=True)

    assert collector._statement_coverage_eligible(partial) is False
    assert collector._statement_coverage_eligible(official) is True
    assert collector._statement_coverage_eligible(mixed) is False


def test_financial_provenance_preserves_complete_and_mixed_capabilities(tmp_path):
    collector = IncrementalAugCollector(tmp_path)
    complete_cn = pd.DataFrame([{
        "source": "AkShare/Sina", "tier": "T3",
        "capability": "complete_table", "scope": "reported_statement_table",
    }])
    source, tier, scope = collector._financial_provenance({"income_statement": complete_cn})
    assert (source, tier, scope) == ("AkShare/Sina", "T3", "reported_statement_table")

    official = pd.DataFrame([{
        "source": "sec_edgar", "tier": "T1",
        "capability": "companyfacts_xbrl", "scope": "selected_xbrl_concepts",
    }])
    partial = pd.DataFrame([{
        "source": "Yahoo fundamentals-timeseries", "tier": "T3",
        "capability": "T3-partial", "scope": "selected_line_items",
    }])
    source, tier, scope = collector._financial_provenance({
        "income_statement": official,
        "cash_flow": partial,
    })
    assert source == "Yahoo fundamentals-timeseries + sec_edgar"
    assert tier == "T3-partial"
    assert scope == "selected_line_items + selected_xbrl_concepts"
