"""Flow and liquidity indicators."""

from __future__ import annotations

from datetime import date
from statistics import mean
from typing import Iterable

from src.derive.base import DerivedMetric, InputFact, build_metric, require_numbers


def turnover_20d(turnover_values: Iterable[InputFact], *, as_of: date) -> DerivedMetric:
    facts = tuple(turnover_values)
    values = require_numbers(facts)
    result = mean(values[-20:]) if values and len(values) >= 20 else None
    return build_metric(
        "flow.turnover_20d.v1",
        as_of=as_of,
        inputs=facts,
        result=result,
        unit="currency_amount_per_day",
        currency=facts[0].value.currency if facts else None,
        metadata={"required_days": 20, "available_days": len(facts)},
    )


def northbound_20d(net_flows: Iterable[InputFact], *, as_of: date) -> DerivedMetric:
    facts = tuple(net_flows)
    values = require_numbers(facts)
    result = sum(values[-20:]) if values and len(values) >= 20 else None
    return build_metric(
        "flow.northbound_20d.v1",
        as_of=as_of,
        inputs=facts,
        result=result,
        unit="currency_amount",
        currency=facts[0].value.currency if facts else None,
        metadata={"required_days": 20, "available_days": len(facts)},
    )


def margin_balance_change(start: InputFact, end: InputFact, *, as_of: date) -> DerivedMetric:
    facts = (start, end)
    values = require_numbers(facts)
    result = values[1] / values[0] - 1 if values and values[0] > 0 else None
    return build_metric("flow.margin_balance_change.v1", as_of=as_of, inputs=facts, result=result, unit="ratio")
