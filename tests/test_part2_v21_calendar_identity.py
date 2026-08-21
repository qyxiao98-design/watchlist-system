from datetime import date, datetime, timezone

import pytest

from src.core.calendar import CalendarDateFact, CalendarDateType
from src.core.value import Tier
from src.gates.gate0 import UniverseGate
from src.ingest.adapters.official import (
    HkexNewsAdapter,
    _assemble_sec_ttm,
    _corresponding_equity_entries,
)
from src.ingest.adapters.base import SourceError
from src.ingest.universe import UniverseBuildResult, UniverseRecord
from src.ingest.warehouse import Warehouse


NOW = datetime(2026, 8, 15, tzinfo=timezone.utc)


def calendar_fact(kind, day, rationale=None):
    return CalendarDateFact(
        day, kind, "sec_edgar_history", Tier.T1, NOW,
        "calendar.test.v1", rationale=rationale,
    )


def test_estimated_calendar_requires_rationale_and_cannot_be_a_value():
    with pytest.raises(ValueError, match="rationale"):
        calendar_fact(CalendarDateType.ESTIMATED, date(2026, 11, 1))
    estimate = calendar_fact(
        CalendarDateType.ESTIMATED, date(2026, 11, 1),
        "依据过去四期节奏；仅作提醒，不进入评分或估值计算",
    )
    with pytest.raises(TypeError, match="cannot enter calculations"):
        estimate.to_actual_value()


def test_actual_calendar_supersedes_estimate_with_history(tmp_path):
    warehouse = Warehouse(tmp_path)
    estimate = calendar_fact(
        CalendarDateType.ESTIMATED, date(2026, 11, 1),
        "依据过去四期节奏；仅作提醒，不进入评分或估值计算",
    )
    actual = CalendarDateFact(
        date(2026, 11, 3), CalendarDateType.ACTUAL, "issuer_ir", Tier.T1,
        NOW, "calendar.actual.v1",
    )
    warehouse.persist_calendar_fact("AAPL", "next_earnings", estimate)
    assert warehouse.calendar_status("AAPL", "next_earnings")["date_type"] == "ESTIMATED"
    warehouse.persist_calendar_fact("AAPL", "next_earnings", actual)
    assert warehouse.calendar_status("AAPL", "next_earnings")["date_type"] == "ACTUAL"
    with warehouse.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM calendar_estimate_history").fetchone()[0] == 1


def test_disclosure_latency_is_measured_even_when_attachment_is_unparseable(tmp_path):
    warehouse = Warehouse(tmp_path)
    published = datetime(2026, 8, 14, 8, tzinfo=timezone.utc)
    warehouse.record_disclosure_capture(
        "2357.HK", "next_earnings", "https://hkex.example/notice.docx",
        published, datetime(2026, 8, 14, 20, tzinfo=timezone.utc),
        status="DATA_UNAVAILABLE",
    )
    with warehouse.connect() as connection:
        row = connection.execute("SELECT * FROM disclosure_latency").fetchone()
    assert row["latency_hours"] == 12
    assert row["status"] == "DATA_UNAVAILABLE"


def test_entity_identity_change_is_a_blocking_gate0_conflict(tmp_path):
    warehouse = Warehouse(tmp_path / "data")
    with warehouse.connect() as connection:
        connection.execute(
            """INSERT INTO symbols(
                symbol,source_values_json,name,market,asset_type,watchers,source_files_json,
                yfinance_symbol,status,resolution_type,entity_id,entity_identifier,
                listing_start_date,risk_flags_json,updated_at
            ) VALUES ('LAZR','[]','old','US','STOCK','WU','[]','LAZR','ACTIVE',NULL,NULL,
                      'SEC-CIK:0001758057','2020-12-03','[]',?)""",
            (NOW.isoformat(),),
        )
    record = UniverseRecord(
        "LAZR", ("LAZR",), "new", "US", "ETF", ("WU",), ("WU.xlsx",), "LAZR",
        entity_identifier="SEC-CIK:0009999999", listing_start_date="2026-06-30",
    )
    class Builder:
        def build(self):
            return UniverseBuildResult(
                [record], [{"source_file":"WU.xlsx","row_count":1,"readable":True,"error":None}]
            )
    result = UniverseGate(
        builder=Builder(), warehouse=warehouse, report_root=tmp_path / "gates"
    ).run(executed_at=NOW)
    assert not result.may_proceed
    assert any(item.name == "universe.entity_identity_stable" and not item.passed for item in result.checks)


def test_hkex_actual_results_excludes_meeting_and_allotment_false_positives(monkeypatch):
    adapter = HkexNewsAdapter({
        "concurrency": 1, "min_interval_seconds": 0, "jitter_seconds": [0, 0],
        "max_retries": 0, "backoff": "exponential",
    })
    rows = [
        {"DATE_TIME": "13/08/2026 19:15", "LONG_TEXT": "Announcements - [Other - Miscellaneous]", "FILE_LINK": "/briefing.pdf"},
        {"DATE_TIME": "08/06/2026 17:00", "LONG_TEXT": "Announcements - [Results of AGM]", "FILE_LINK": "/agm.pdf"},
        {"DATE_TIME": "26/05/2026 17:00", "LONG_TEXT": "Announcements - [Quarterly Results]", "FILE_LINK": "/q1.pdf"},
    ]
    monkeypatch.setattr(adapter, "_search", lambda *args, **kwargs: rows)
    notices = adapter.actual_results_notices("2026.HK", today=date(2026, 8, 15))
    assert [item["FILE_LINK"] for item in notices] == ["/q1.pdf"]


def test_sec_ttm_uses_annual_plus_current_ytd_less_prior_ytd():
    entries = [
        {"start": "2025-01-01", "end": "2025-12-31", "val": 100, "accn": "annual", "fy": 2025, "fp": "FY", "form": "10-K", "filed": "2026-02-01"},
        {"start": "2026-01-01", "end": "2026-06-30", "val": 70, "accn": "quarter", "fy": 2026, "fp": "Q2", "form": "10-Q", "filed": "2026-08-01"},
        {"start": "2026-04-01", "end": "2026-06-30", "val": 40, "accn": "quarter", "fy": 2026, "fp": "Q2", "form": "10-Q", "filed": "2026-08-01"},
        {"start": "2025-01-01", "end": "2025-06-30", "val": 50, "accn": "quarter", "fy": 2026, "fp": "Q2", "form": "10-Q", "filed": "2026-08-01"},
    ]
    item, value, accessions = _assemble_sec_ttm(entries)
    assert item["end"] == "2026-06-30"
    assert value == 120
    assert accessions == ["annual", "quarter", "quarter"]


def test_sec_equity_pair_uses_corresponding_prior_period():
    entries = [
        {"end": "2025-06-28", "val": 80, "accn": "old", "form": "10-Q", "filed": "2025-08-01"},
        {"end": "2026-06-27", "val": 120, "accn": "new", "form": "10-Q", "filed": "2026-08-01"},
        {"end": "2026-03-28", "val": 110, "accn": "q1", "form": "10-Q", "filed": "2026-05-01"},
    ]

    ending, beginning = _corresponding_equity_entries(entries)

    assert ending["val"] == 120
    assert beginning["val"] == 80


def test_sec_equity_pair_does_not_fallback_to_latest_equity():
    entries = [
        {"end": "2026-03-28", "val": 110, "accn": "q1", "form": "10-Q", "filed": "2026-05-01"},
        {"end": "2026-06-27", "val": 120, "accn": "new", "form": "10-Q", "filed": "2026-08-01"},
    ]

    with pytest.raises(SourceError, match="beginning equity"):
        _corresponding_equity_entries(entries)
