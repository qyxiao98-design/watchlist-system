"""Valuation-derived indicators."""

from __future__ import annotations

from datetime import date
from statistics import median
from typing import Iterable

from src.derive.base import DerivedMetric, InputFact, build_metric, require_numbers


def ev_ebitda(enterprise_value: InputFact, ebitda: InputFact, *, as_of: date) -> DerivedMetric:
    facts = (enterprise_value, ebitda)
    values = require_numbers(facts)
    result = values[0] / values[1] if values and values[1] > 0 else None
    return build_metric("valuation.ev_ebitda.v1", as_of=as_of, inputs=facts, result=result, unit="x")


def industry_median_pe(pe_values: Iterable[InputFact], *, as_of: date) -> DerivedMetric:
    facts = tuple(pe_values)
    numbers = [item.value.value for item in facts if item.value.value is not None and item.value.value > 0]
    result = median(numbers) if numbers else None
    return build_metric(
        "valuation.industry_median_pe.v1",
        as_of=as_of,
        inputs=facts,
        result=result,
        unit="x",
        metadata={"sample_size": len(numbers), "excluded_nonpositive": len(facts) - len(numbers)},
    )


def ah_premium(
    a_price: InputFact,
    fx_a_to_h: InputFact,
    h_price: InputFact,
    *,
    as_of: date,
) -> DerivedMetric:
    facts = (a_price, fx_a_to_h, h_price)
    same_day = all(item.value.as_of == as_of for item in facts)
    values = require_numbers(facts)
    result = (
        values[0] * values[1] / values[2] - 1
        if same_day and values and values[2] > 0 else None
    )
    return build_metric(
        "valuation.ah_premium.v1",
        as_of=as_of,
        inputs=facts,
        result=result,
        unit="ratio",
        metadata={"same_day": same_day},
    )
