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
    assert payload["routes"]["cn_current_price"]["fallback"][0]["source"] == "akshare_sina"
    assert payload["routes"]["hk_current_price"]["fallback"][0]["source"] == "akshare_sina_hk"
    assert payload["routes"]["us_current_price"]["fallback"][0]["source"] == "akshare_sina_us"
    assert payload["routes"]["us_daily_bars"]["fallback"][0]["source"] == "akshare_sina_us"
    assert payload["routes"]["us_earnings_calendar"]["fallback"][0]["source"] == "finnhub"
    assert payload["blocked_sources"]["yahoo_info"]["status"] == "BLOCKED"


def test_ten_industry_factor_templates_are_active():
    templates = sorted(path for path in (CONFIG_ROOT / "factors").glob("T*.yaml"))
    assert len(templates) == 10
    assert all(load(path)["status"] == "active" for path in templates)


def test_industry_templates_match_holdings_derived_specification():
    expected = {
        "T1_半导体与电子硬件.yaml": ("T1", "半导体与电子硬件"),
        "T2_生物科技与制药.yaml": ("T2", "生物科技与制药"),
        "T3_有色金属与矿业.yaml": ("T3", "有色金属与矿业"),
        "T4_新能源制造.yaml": ("T4", "新能源制造"),
        "T5_电力与公用事业.yaml": ("T5", "电力与公用事业"),
        "T6_金融.yaml": ("T6", "金融"),
        "T7_互联网与软件.yaml": ("T7", "互联网与软件"),
        "T8_数字资产关联.yaml": ("T8", "数字资产关联"),
        "T9_未盈利前沿科技.yaml": ("T9", "未盈利前沿科技"),
        "T10_消费与零售.yaml": ("T10", "消费与零售"),
    }
    actual = {path.name: load(path) for path in (CONFIG_ROOT / "factors").glob("T*.yaml")}
    assert set(actual) == set(expected)
    for filename, (template_id, industry) in expected.items():
        assert actual[filename]["template_id"] == template_id
        assert actual[filename]["industry"] == industry
        assert "disabled_factors" in actual[filename]


def test_required_subprofiles_and_base_disabled_factor_slot_exist():
    t2 = load(CONFIG_ROOT / "factors" / "T2_生物科技与制药.yaml")
    t10 = load(CONFIG_ROOT / "factors" / "T10_消费与零售.yaml")
    base = load(CONFIG_ROOT / "factors" / "_base.yaml")
    assert set(t2["subprofiles"]) == {
        "T2A_biotech_preprofit",
        "T2B_pharma_profitable",
    }
    assert set(t10["subprofiles"]) == {
        "T10A_brand_consumer",
        "T10B_agriculture_cyclical",
    }
    assert "disabled_factors" in base
