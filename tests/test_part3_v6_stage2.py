from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from src.core.value import Tier, Value
from src.gates.gate0 import UniverseGate
from src.ingest.universe import UniverseBuilder, parse_zesong_watchlist
from src.ingest.warehouse import Warehouse
from src.score.router import RoutingFacts, TemplateRouter


FIXTURES = Path(__file__).parent / "fixtures"


def build_fixture():
    return UniverseBuilder(input_dir=FIXTURES).build()


def test_zesong_parser_handles_prefix_price_and_exchange_inference():
    rows = parse_zesong_watchlist(FIXTURES / "ZESONG.xlsx", "ZESONG")
    assert len(rows) == 7
    hk = next(item for item in rows if item.source_value == "HK2259")
    assert hk.snapshot_price == 135.1
    assert hk.snapshot_currency == "HKD"

    result = build_fixture()
    records = {item.symbol: item for item in result.records}
    assert records["2259.HK"].watchers == ("ZESONG",)
    assert records["600362.SH"].resolution_type == "INFERRED"
    assert records["002653.SZ"].resolution_type == "INFERRED"
    assert records["000603.SZ"].resolution_type == "INFERRED"
    assert records["513120.SH"].watcher_label == "SHEN / ZESONG"
    inferred = {
        item["source_value"]: item["resolved_to"] for item in result.inferred_items
        if item.get("watcher") == "ZESONG"
    }
    assert inferred == {
        "513120": "513120.SH", "002475": "002475.SZ",
        "603667": "603667.SH", "600362": "600362.SH",
        "002653": "002653.SZ", "000603": "000603.SZ",
    }


def test_zesong_snapshot_cannot_enter_fact_layer(tmp_path):
    warehouse = Warehouse(tmp_path)
    snapshot_value = Value(
        135.1, "watchlist_excel", Tier.T3, date(2026, 8, 22),
        datetime(2026, 8, 22, tzinfo=timezone.utc),
        "imported.zesong.price.v1", currency="HKD",
    )
    with pytest.raises(ValueError, match="cannot enter fact_values"):
        warehouse.persist_value("2259.HK", "current_price", snapshot_value)


def test_xiao_defaults_are_visible_but_reference_assets_are_not_scored():
    result = build_fixture()
    records = {item.symbol: item for item in result.records}
    assert records["SMH"].asset_type == "ETF"
    assert records["GE"].name == "GE Aerospace"
    assert records["BTC-USD"].asset_type == "CRYPTO"
    assert records["BTC-USD"].watchers == ("XIAO",)
    assert result.non_tradable_watch == [{
        "name": "SpaceX", "symbol": None, "watcher": "XIAO",
        "status": "non_tradable_watch", "scoring_eligible": False,
        "decision": "HUMAN_DECIDED",
        "note": "Private company; news tracking only. No substitute ticker inferred.",
    }]
    router = TemplateRouter()
    for symbol in ("SMH", "BTC-USD"):
        route = router.route(RoutingFacts(
            symbol, records[symbol].market, records[symbol].asset_type
        ))
        assert not route.scoring_eligible
        assert route.template_id is None
    ge_route = router.route(RoutingFacts("GE", "US", "STOCK"))
    assert ge_route.template_id == "T4"
    assert ge_route.scoring_eligible


def test_five_party_watcher_order_is_fixed():
    result = build_fixture()
    records = {item.symbol: item for item in result.records}
    assert records["OVERLAP"].watcher_label == "AUG / SHEN / WU"
    assert records["513120.SH"].watcher_label == "SHEN / ZESONG"
    assert records["MSFT"].watcher_label == "SHEN / XIAO"


def test_missing_identity_is_listed_without_hiding_identity_changes(tmp_path):
    warehouse = Warehouse(tmp_path / "data")
    gate = UniverseGate(
        builder=UniverseBuilder(input_dir=FIXTURES),
        warehouse=warehouse,
        identity_resolver=None,
        report_root=tmp_path / "gates",
    )
    result = gate.run(executed_at=datetime(2026, 8, 22, tzinfo=timezone.utc))
    identity_check = next(
        item for item in result.checks if item.name == "universe.entity_identity_stable"
    )
    assert identity_check.passed
    preview = gate._load_preview(result.report_id)
    assert "GE" in preview["sections"]["F_automatic_actions"]["missing_entity_identities"]
    assert preview["sections"]["F_automatic_actions"]["non_tradable_watch"][0]["name"] == "SpaceX"
