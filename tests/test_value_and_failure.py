from datetime import date, datetime, timezone

import pytest

from src.core.ai import AIDraftState
from src.core.failure import FailureClass
from src.core.value import Tier, Value


def valid_value(**overrides):
    values = {
        "value": 12.5,
        "source": "sec_edgar",
        "tier": Tier.T1,
        "as_of": date(2026, 6, 30),
        "fetched": datetime(2026, 8, 15, tzinfo=timezone.utc),
        "method": "valuation.pe_ttm.v2",
        "currency": "USD",
        "unit": "x",
    }
    values.update(overrides)
    return Value(**values)


def test_value_serializes_with_complete_provenance():
    record = valid_value().to_record()
    assert record["value"] == 12.5
    assert record["source"] == "sec_edgar"
    assert record["tier"] == "T1"
    assert record["as_of"] == "2026-06-30"
    assert record["fetched"].endswith("+00:00")
    assert record["method"] == "valuation.pe_ttm.v2"


@pytest.mark.parametrize(
    ("override", "error"),
    [
        ({"source": ""}, ValueError),
        ({"tier": "T1"}, TypeError),
        ({"as_of": datetime(2026, 6, 30, tzinfo=timezone.utc)}, TypeError),
        ({"fetched": datetime(2026, 8, 15)}, ValueError),
        ({"method": ""}, ValueError),
        ({"value": float("nan")}, ValueError),
    ],
)
def test_value_rejects_missing_or_invalid_required_metadata(override, error):
    with pytest.raises(error):
        valid_value(**override)


def test_null_value_keeps_metadata_instead_of_guessing():
    item = valid_value(value=None)
    assert item.value is None
    assert item.source == "sec_edgar"


def test_failure_classes_match_global_rule_g7():
    assert {item.value for item in FailureClass} == {
        "DATA_AVAILABLE", "RATE_LIMITED", "DATA_UNAVAILABLE",
        "BLOCKED", "SYMBOL_INVALID", "NOT_TESTED", "CHECK_ERROR",
    }


def test_ai_output_stays_draft_until_named_human_confirmation():
    draft = AIDraftState()
    confirmed = draft.confirm("reviewer", datetime(2026, 8, 15, tzinfo=timezone.utc))
    assert draft.ai_draft and draft.confirmed_by is None
    assert not confirmed.ai_draft and confirmed.confirmed_by == "reviewer"


def test_ai_confirmation_requires_timezone_aware_timestamp():
    with pytest.raises(ValueError):
        AIDraftState().confirm("reviewer", datetime(2026, 8, 15))
