from pathlib import Path

from scripts.validate_ranking_pools import build_c1_snapshot
from src.derive.ranking_pool import (
    PoolLevel,
    SampleDisposition,
    assess_sample_size,
    configured_pool_selections,
    load_ranking_pool_config,
)


def test_c1_selects_explicit_three_market_fallbacks():
    config = load_ranking_pool_config()
    selections = configured_pool_selections(config)

    assert set(selections) == {"CN", "HK", "US"}
    assert all(item.level is PoolLevel.L3 for item in selections.values())
    assert all(item.l1_status == "UNAVAILABLE" for item in selections.values())
    assert all(item.l2_status == "UNAVAILABLE" for item in selections.values())


def test_c1_sample_rules_follow_configured_100_30_thresholds():
    rules = load_ranking_pool_config()["sample_rules"]
    kwargs = {
        "normal_minimum": rules["normal_minimum"],
        "caution_minimum": rules["caution_minimum"],
        "caution_label": rules["caution_label"],
    }

    assert assess_sample_size(100, **kwargs).disposition is SampleDisposition.NORMAL
    caution = assess_sample_size(30, **kwargs)
    assert caution.disposition is SampleDisposition.CAUTION
    assert caution.usable and caution.annotation == "样本量偏小(N=30)"
    unavailable = assess_sample_size(29, **kwargs)
    assert unavailable.disposition is SampleDisposition.UNAVAILABLE
    assert not unavailable.usable


def test_c1_snapshot_reproduces_part2_accepted_coverage():
    payload = build_c1_snapshot(Path("."))

    assert payload["markets"]["CN"]["coverage"] == {
        "PE": 23,
        "PB": 23,
        "PS": 26,
        "ROE": 23,
    }
    assert payload["markets"]["HK"]["coverage"] == {
        "PE": 41,
        "PB": 52,
        "PS": 52,
        "ROE": 52,
    }
    assert payload["markets"]["US"]["coverage"] == {
        "PE": 25,
        "PB": 41,
        "PS": 43,
        "ROE": 48,
    }
