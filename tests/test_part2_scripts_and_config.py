from pathlib import Path

import yaml


def test_three_runtime_scripts_do_not_import_model_services():
    forbidden = ("open" + "ai", "anthropic", "gemini", "chatcompletion")
    for name in ("daily_ingest.py", "health_check.py", "heartbeat.py"):
        text = (Path("scripts") / name).read_text(encoding="utf-8").lower()
        assert not any(item in text for item in forbidden)


def test_part2_configs_are_versioned_and_all_routes_avoid_quote_summary():
    for name in ("universe.yaml", "sources.yaml", "dual_listings.yaml", "foreign_issuer_ir.yaml", "gates.yaml"):
        payload = yaml.safe_load((Path("config") / name).read_text(encoding="utf-8"))
        assert payload["schema_version"] and payload["config_version"] and payload["effective_date"]
    text = (Path("config") / "sources.yaml").read_text(encoding="utf-8").lower()
    assert "quotesummary" in text
    routes = yaml.safe_load((Path("config") / "sources.yaml").read_text(encoding="utf-8"))["routes"]
    assert "quotesummary" not in str(routes).lower()


def test_yahoo_financial_fallbacks_are_declared_partial():
    sources = yaml.safe_load((Path("config") / "sources.yaml").read_text(encoding="utf-8"))
    for market in ("hk", "us"):
        fallback = sources["routes"][f"{market}_financial_statements"]["fallback"]
        yahoo = next(item for item in fallback if item["source"] == "yahoo_fundamentals_timeseries")
        assert yahoo["tier"] == "T3"
        assert yahoo["capability"] == "T3-partial"
        assert yahoo["scope"] == "selected_line_items"


def test_universe_uses_environment_directory_and_relative_filenames():
    payload = yaml.safe_load((Path("config") / "universe.yaml").read_text(encoding="utf-8"))

    assert payload["input_directory"]["environment_variable"] == "WATCHLIST_INPUT_DIR"
    assert payload["input_directory"]["default_relative_path"] == "inputs"
    assert all(not Path(item["path"]).is_absolute() for item in payload["files"].values())


def test_launchd_configs_exist_for_all_three_scripts():
    files = sorted((Path("config") / "launchd").glob("*.plist"))
    assert len(files) == 3
