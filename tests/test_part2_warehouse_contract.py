from datetime import date, datetime, timezone

import pandas as pd
import pytest

from src.core.value import Tier, Value
from src.ingest.warehouse import Warehouse


def value(**overrides):
    payload = {
        "value": 12.5, "source": "sec_edgar", "tier": Tier.T1,
        "as_of": date(2026, 6, 30),
        "fetched": datetime(2026, 8, 15, tzinfo=timezone.utc),
        "method": "financial.net_income.v1", "currency": "USD", "unit": "USD",
        "source_url": "https://www.sec.gov/example",
    }
    payload.update(overrides)
    return Value(**payload)


def test_no_bare_float_persisted(tmp_path):
    with pytest.raises(TypeError):
        Warehouse(tmp_path).persist_value("AAPL", "net_income", 12.5)


def test_value_roundtrip(tmp_path):
    warehouse = Warehouse(tmp_path)
    original = value()
    loaded = warehouse.read_value(warehouse.persist_value("AAPL", "net_income", original))
    assert loaded == original


def test_null_preserved(tmp_path):
    warehouse = Warehouse(tmp_path)
    loaded = warehouse.read_value(
        warehouse.persist_value("AAPL", "pe_ttm", value(value=None))
    )
    assert loaded.value is None


def test_tier_persisted(tmp_path):
    warehouse = Warehouse(tmp_path)
    loaded = warehouse.read_value(warehouse.persist_value("AAPL", "net_income", value()))
    assert loaded.tier is Tier.T1


def test_pit_violation_rejected(tmp_path):
    warehouse = Warehouse(tmp_path)
    with pytest.raises(ValueError, match="PIT violation"):
        warehouse.persist_value(
            "AAPL", "net_income", value(),
            used_on=date(2026, 7, 20), disclosure_date=date(2026, 7, 31),
        )


def test_aug_imported_valuation_is_separate_and_rejected_by_fact_layer(tmp_path):
    warehouse = Warehouse(tmp_path)
    snapshot = {
        "symbol": "AAPL", "as_of": "2026-08-16", "current_price": 200.0,
        "currency": "USD", "pe_ttm": 25.0, "pb_mrq": 10.0, "ps_ttm": 7.0,
        "eps_ttm": 8.0, "peg": 2.0, "forecast_net_income_yoy": 9.0,
        "financial_basis": "Yahoo TTM口径", "remark": "", "source": "AUG_excel",
        "tier": "T3", "source_file": "AUG.xlsx", "row_number": 2,
    }
    warehouse.persist_imported_valuation_snapshot(snapshot)
    imported = warehouse.imported_valuation_snapshots()
    assert len(imported) == 1
    assert imported[0]["source"] == "AUG_excel"
    with pytest.raises(ValueError, match="cannot enter fact_values"):
        warehouse.persist_value(
            "AAPL", "pe_ttm",
            value(value=25.0, source="AUG_excel", tier=Tier.T3, method="imported.aug.pe.v1"),
        )


def test_incremental_price_write_is_idempotent_and_backfillable(tmp_path):
    warehouse = Warehouse(tmp_path)
    first = value(as_of=date(2026, 8, 14), value=100, method="market.close.v1")
    second = value(as_of=date(2026, 8, 15), value=101, method="market.close.v1")
    path = warehouse.append_price_row("US", "AAPL", first.as_of, {"close_raw": first, "close_qfq": first})
    warehouse.append_price_row("US", "AAPL", first.as_of, {"close_raw": first, "close_qfq": first})
    warehouse.append_price_row("US", "AAPL", second.as_of, {"close_raw": second, "close_qfq": second})
    frame = pd.read_parquet(path)
    assert len(frame) == 2
    assert frame["date"].is_unique
    assert list(frame["close_raw"]) == [100, 101]
