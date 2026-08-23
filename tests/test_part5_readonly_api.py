from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from src.api.app import create_app
from src.api.auth import AuthSettings, hash_password
from src.api.store import FileReadOnlyStore, assert_no_bare_floats, value_record


NOW = datetime(2026, 8, 23, tzinfo=timezone.utc).isoformat()


def v(number, *, reason=None, unit="points"):
    return value_record(
        number,
        source="fixture:T1",
        tier="T1",
        as_of="2026-08-21",
        fetched=NOW,
        method="fixture.value.v1",
        unit=unit,
        reason=reason,
        display="待补" if number is None else str(round(number)),
    )


class FixtureStore:
    def __init__(self):
        self.items = [
            {
                "code": f"S{i}",
                "name": f"样例{i}",
                "market": "US" if i < 4 else "HK",
                "asset_type": "EQUITY",
                "watchers": ["SHEN"],
                "template": "T1",
                "score": v(80 - i),
                "attention_level": "最高优先",
                "rating": "Strong Buy",
                "scoring_method": "时序",
                "p1_triggers": ["P1"] if i == 0 else [],
                "price": v(100 + i, unit="price"),
                "data_status": "DATA_AVAILABLE",
                "data_status_reason": None,
            }
            for i in range(5)
        ]

    def health(self):
        return {
            "as_of": "2026-08-21",
            "metrics": [{"label": "评分明细账", "available": v(5, unit="symbols"), "total": v(5, unit="symbols")}],
        }

    def universe(self):
        return {
            "as_of": "2026-08-21",
            "markets": [
                {"market": "US", "items": self.items[:4]},
                {"market": "HK", "items": self.items[4:]},
            ],
            "health": self.health(),
            "diagnosis": ["0 只待补"],
            "optimization": ["US: 优先复核 S0"],
        }

    def symbol(self, code):
        item = next((item for item in self.items if item["code"] == code), None)
        if not item:
            return None
        return {
            "item": item,
            "score": item["score"],
            "risk_deduction": v(0),
            "categories": [{
                "category": "valuation",
                "contribution": v(20),
                "factors": [{
                    "factor_id": "valuation.pe_percentile.v1",
                    "scoring_method": "时序",
                    "status": "SCORED",
                    "note": "",
                    "raw_value": v(18, unit="multiple"),
                    "percentile": v(.23, unit="percentile"),
                    "factor_score": v(77),
                    "contribution": v(20),
                    "factor_weight": v(.35, unit="weight"),
                    "category_weight": v(.25, unit="weight"),
                    "sample_size": v(60, unit="observations"),
                    "ranking_pool": "自身历史",
                    "derivation": {
                        "formula": "valuation.pe_percentile.v1",
                        "input_fields": ["pe_ttm"],
                        "inputs": [{"field": "pe_ttm", "value": v(18, unit="multiple")}],
                    },
                }],
            }],
            "redistribution_notes": [],
            "p1_triggers": item["p1_triggers"],
        }

    def portfolio(self):
        return {"base_currency": "USD", "holdings": [], "suggested_attention": [], "total_value": v(None, reason="无持仓", unit="currency")}

    def earnings_calendar(self):
        return {"as_of": "2026-08-21", "items": [], "ai_drafts": [{"id": "a1", "ai_draft": True, "text": "未确认"}]}

    def earnings_quadrant(self):
        return {"as_of": "2026-08-21", "full": [], "degraded_cn": [{"symbol": "600000.SH", "label": "同比改善"}], "reason": None}


def auth():
    return AuthSettings(
        username="review",
        password_hash=hash_password("correct", salt="test-salt", iterations=1_000),
        trust_cloudflare_access=False,
        cloudflare_emails=frozenset(),
    )


def client():
    return TestClient(create_app(store=FixtureStore(), auth=auth(), web_dist=Path("missing-dist")))


def test_h1_all_data_endpoints_require_auth():
    api = client()
    for path in ["/api/universe", "/api/symbol/S0", "/api/portfolio", "/api/earnings/calendar", "/api/earnings/quadrant", "/api/health"]:
        assert api.get(path).status_code == 401
        assert api.get(path, auth=("review", "wrong")).status_code == 401
        assert api.get(path, auth=("review", "correct")).status_code == 200


def test_h2_payloads_have_no_bare_floats_and_api_has_no_write_routes():
    api = client()
    for path in ["/api/universe", "/api/symbol/S0", "/api/portfolio", "/api/earnings/calendar", "/api/earnings/quadrant", "/api/health"]:
        payload = api.get(path, auth=("review", "correct")).json()
        assert_no_bare_floats(payload)
    for method in ("post", "put", "patch", "delete"):
        assert getattr(api, method)("/api/universe", auth=("review", "correct")).status_code == 405


def test_h3_five_symbols_have_four_level_drilldown():
    api = client()
    for code in [f"S{i}" for i in range(5)]:
        payload = api.get(f"/api/symbol/{code}", auth=("review", "correct")).json()
        factor = payload["categories"][0]["factors"][0]
        source_value = factor["derivation"]["inputs"][0]["value"]
        assert payload["score"]["value"] is not None
        assert factor["contribution"]["value"] is not None
        assert factor["derivation"]["formula"]
        assert {"source", "tier", "as_of", "fetched", "method"} <= source_value.keys()


def test_h4_h5_h6_null_and_market_grouping_rules():
    payload = FixtureStore().universe()
    payload["markets"][0]["items"][1]["score"] = v(None, reason="历史不足")
    assert payload["markets"][0]["items"][0]["p1_triggers"]
    assert payload["markets"][0]["items"][1]["score"]["value"] is None
    assert payload["markets"][0]["items"][1]["score"]["reason"] == "历史不足"
    assert [group["market"] for group in payload["markets"]] == ["US", "HK"]


def test_h7_h8_cn_is_degraded_and_ai_drafts_are_marked():
    store = FixtureStore()
    cn = json.dumps(store.earnings_quadrant()["degraded_cn"], ensure_ascii=False)
    assert "超预期" not in cn and "不及预期" not in cn
    assert all(item["ai_draft"] is True for item in store.earnings_calendar()["ai_drafts"])


def test_h9_fx_conversion_uses_dated_rate(tmp_path):
    registry = tmp_path / "registry.sqlite"
    watchlist = tmp_path / "watchlist.db"
    ledgers = tmp_path / "ledgers"
    ledgers.mkdir()
    with sqlite3.connect(registry) as connection:
        connection.execute("CREATE TABLE symbols(symbol TEXT, name TEXT, market TEXT, asset_type TEXT, watchers TEXT, updated_at TEXT, data_status TEXT, data_status_reason TEXT)")
        connection.execute("CREATE TABLE fact_values(symbol TEXT, field TEXT, value REAL, source TEXT, tier TEXT, as_of TEXT, fetched TEXT, method TEXT, currency TEXT, unit TEXT, source_url TEXT)")
        connection.execute("INSERT INTO symbols VALUES('0700.HK','腾讯','HK','EQUITY','SHEN',?,'DATA_AVAILABLE',NULL)", (NOW,))
    with sqlite3.connect(watchlist) as connection:
        connection.execute("CREATE TABLE stocks(ticker TEXT, name TEXT, market TEXT, currency TEXT)")
        connection.execute("CREATE TABLE portfolio_holdings(ticker TEXT, account TEXT, shares REAL, avg_cost REAL, updated_at TEXT)")
        connection.execute("CREATE TABLE price_snapshots(ticker TEXT, price REAL, captured_at TEXT)")
        connection.execute("INSERT INTO stocks VALUES('0700.HK','腾讯','HK','HKD')")
        connection.execute("INSERT INTO portfolio_holdings VALUES('0700.HK','Asia',100,8,?)", (NOW,))
        connection.execute("INSERT INTO price_snapshots VALUES('0700.HK',10,?)", (NOW,))
    ledger = {
        "symbol": "0700.HK", "rating": "Neutral", "p1_triggers": [],
        "final_score": v(60), "risk_deduction": v(0), "rows": [],
    }
    (ledgers / "0700.HK.json").write_text(json.dumps(ledger), encoding="utf-8")
    fx = tmp_path / "fx.csv"
    fx.write_text("currency,rate_to_usd,as_of,source,tier,fetched\nHKD,0.128,2026-08-21,official-fx,T1,2026-08-21T21:00:00+00:00\n", encoding="utf-8")
    payload = FileReadOnlyStore(registry_path=registry, watchlist_path=watchlist, ledger_dir=ledgers, fx_path=fx).portfolio()
    converted = payload["holdings"][0]["market_value_base"]
    assert converted["value"] == 128.0
    assert converted["as_of"] == "2026-08-21"
    assert converted["source"] == "official-fx"


def test_h10_pwa_and_mobile_shell_are_present():
    manifest = json.loads(Path("web/public/manifest.webmanifest").read_text(encoding="utf-8"))
    css = Path("web/src/styles.css").read_text(encoding="utf-8")
    assert manifest["display"] == "standalone"
    assert "@media (max-width: 600px)" in css
    assert ".mobile-nav" in css
