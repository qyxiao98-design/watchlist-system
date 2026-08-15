from pathlib import Path

import yaml


CONFIG_ROOT = Path("config")


def load(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_all_versioned_yaml_has_version_and_effective_date():
    for path in CONFIG_ROOT.rglob("*.yaml"):
        payload = load(path)
        assert payload.get("config_version") or payload.get("template_version"), path
        assert payload.get("effective_date"), path


def test_seven_gates_are_configured_without_code_thresholds():
    payload = load(CONFIG_ROOT / "gates.yaml")
    assert set(payload["gates"]) == {f"GATE-{index}" for index in range(7)}
    assert payload["gates"]["GATE-0"]["on_failure"] == "BLOCK"
    assert payload["gates"]["GATE-1"]["on_failure"] == "DEGRADE"


def test_stage_zero_source_routes_and_blocked_yahoo_are_recorded():
    payload = load(CONFIG_ROOT / "sources.yaml")
    assert payload["routes"]["cn_daily_bars"]["fallback"][0]["source"] == "mootdx"
    assert payload["routes"]["us_earnings_calendar"]["fallback"][0]["source"] == "finnhub"
    assert payload["blocked_sources"]["yahoo_info"]["status"] == "BLOCKED"


def test_ten_industry_factor_skeletons_exist():
    templates = sorted(path for path in (CONFIG_ROOT / "factors").glob("T*.yaml"))
    assert len(templates) == 10
    assert all(load(path)["status"] == "skeleton" for path in templates)
