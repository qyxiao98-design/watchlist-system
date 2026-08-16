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


def test_launchd_configs_exist_for_all_three_scripts():
    files = sorted((Path("config") / "launchd").glob("*.plist"))
    assert len(files) == 3
