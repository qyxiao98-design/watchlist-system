from datetime import datetime, timezone

from src.ingest.warehouse import Warehouse
from src.ingest.universe import UniverseRecord
from src.score.coverage import calculate_d12


def test_d12_reports_effective_and_full_denominators():
    result = calculate_d12(
        stock_symbols=["A", "B", "C", "D", "E"],
        scored_symbols=["A", "B"],
        pending_symbols=["C"],
        negative_profit_symbols=["D"],
        insufficient_history_symbols=["E"],
    )

    assert result.effective_denominator == 2
    assert result.effective_ratio_pct == 100.0
    assert result.full_denominator == 3
    assert result.full_ratio_pct == 66.67
    assert result.pending_backfill == ("C",)


def test_pending_status_is_visible_and_can_be_cleared(tmp_path):
    warehouse = Warehouse(tmp_path)
    with warehouse.connect() as connection:
        connection.execute(
            """
            INSERT INTO symbols(
                symbol,source_values_json,name,market,asset_type,watchers,
                source_files_json,status,risk_flags_json,updated_at
            ) VALUES ('AAPL','[]','Apple','US','STOCK','SHEN','[]','ACTIVE','[]',?)
            """,
            (datetime.now(timezone.utc).isoformat(),),
        )
    timestamp = datetime(2026, 8, 22, tzinfo=timezone.utc)
    warehouse.mark_data_status(
        "AAPL", "PENDING_BACKFILL", reason="akshare_rate_limited", updated_at=timestamp
    )
    assert warehouse.pending_backfill_symbols() == ["AAPL"]
    row = warehouse.active_symbols()[0]
    assert row["data_status_reason"] == "akshare_rate_limited"

    warehouse.mark_data_status(
        "AAPL", "DATA_AVAILABLE", reason=None, updated_at=timestamp
    )
    assert warehouse.pending_backfill_symbols() == []


def test_pending_status_requires_reason(tmp_path):
    warehouse = Warehouse(tmp_path)
    try:
        warehouse.mark_data_status(
            "MISSING", "PENDING_BACKFILL", reason=None,
            updated_at=datetime.now(timezone.utc),
        )
    except ValueError as exc:
        assert "requires a reason" in str(exc)
    else:
        raise AssertionError("missing pending reason must fail")


def test_reference_identity_repair_is_limited_and_audited(tmp_path):
    warehouse = Warehouse(tmp_path)
    timestamp = datetime(2026, 8, 22, tzinfo=timezone.utc)
    with warehouse.connect() as connection:
        for symbol, asset_type, identifier in (
            ("000001.SH", "INDEX", "CN-NAME:Wrong Company"),
            ("AAPL", "STOCK", "SEC-CIK:0000320193"),
        ):
            connection.execute(
                """
                INSERT INTO symbols(
                    symbol,source_values_json,name,market,asset_type,watchers,
                    source_files_json,status,entity_identifier,risk_flags_json,updated_at
                ) VALUES (?,?,?,?,?,'SHEN','[]','ACTIVE',?,'[]',?)
                """,
                (symbol, "[]", symbol, "CN" if symbol.endswith(".SH") else "US",
                 asset_type, identifier, timestamp.isoformat()),
            )
    records = [
        UniverseRecord(
            symbol="000001.SH", source_values=("000001.SH",), name="上证指数",
            market="CN", asset_type="INDEX", watchers=("SHEN",),
            source_files=("SHEN.xlsx",), yfinance_symbol="000001.SS",
            entity_identifier="REFERENCE:000001.SH", listing_start_date="2013-06-20",
        ),
        UniverseRecord(
            symbol="AAPL", source_values=("AAPL",), name="Apple", market="US",
            asset_type="STOCK", watchers=("SHEN",), source_files=("SHEN.xlsx",),
            yfinance_symbol="AAPL", entity_identifier="SEC-CIK:0000320193",
        ),
    ]

    assert warehouse.reconcile_reference_identities(records, corrected_at=timestamp) == ["000001.SH"]
    rows = {row["symbol"]: row for row in warehouse.active_symbols()}
    assert rows["000001.SH"]["entity_identifier"] == "REFERENCE:000001.SH"
    assert rows["AAPL"]["entity_identifier"] == "SEC-CIK:0000320193"
    with warehouse.connect() as connection:
        audit = connection.execute("SELECT * FROM identity_corrections").fetchall()
    assert len(audit) == 1
