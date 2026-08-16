"""Quality and cash-conversion indicators."""

from __future__ import annotations

from datetime import date
from typing import Iterable

import numpy as np

from src.derive.base import DerivedMetric, InputFact, build_metric, require_numbers


def roic(nopat: InputFact, invested_capital: InputFact, *, as_of: date) -> DerivedMetric:
    facts = (nopat, invested_capital)
    values = require_numbers(facts)
    result = values[0] / values[1] if values and values[1] > 0 else None
    return build_metric("quality.roic.v1", as_of=as_of, inputs=facts, result=result, unit="ratio")


def gross_margin_trend(margins: Iterable[InputFact], *, as_of: date) -> DerivedMetric:
    facts = tuple(margins)
    values = require_numbers(facts)
    result = None
    if values and len(values) >= 2:
        result = float(np.polyfit(np.arange(len(values)), np.asarray(values), 1)[0])
    return build_metric(
        "quality.gross_margin_trend.v1",
        as_of=as_of,
        inputs=facts,
        result=result,
        unit="ratio_per_quarter",
        metadata={"quarters": len(facts)},
    )


def accrual_ratio(
    net_income: InputFact,
    operating_cash_flow: InputFact,
    total_assets: InputFact,
    *,
    as_of: date,
) -> DerivedMetric:
    facts = (net_income, operating_cash_flow, total_assets)
    values = require_numbers(facts)
    result = (values[0] - values[1]) / values[2] if values and values[2] > 0 else None
    return build_metric("quality.accrual_ratio.v1", as_of=as_of, inputs=facts, result=result, unit="ratio")


def shareholder_yield(
    dividends: InputFact,
    net_buybacks: InputFact,
    market_cap: InputFact,
    *,
    as_of: date,
) -> DerivedMetric:
    facts = (dividends, net_buybacks, market_cap)
    values = require_numbers(facts)
    result = (values[0] + values[1]) / values[2] if values and values[2] > 0 else None
    return build_metric("quality.shareholder_yield.v1", as_of=as_of, inputs=facts, result=result, unit="ratio")


def fcf_conversion(free_cash_flow: InputFact, net_income: InputFact, *, as_of: date) -> DerivedMetric:
    facts = (free_cash_flow, net_income)
    values = require_numbers(facts)
    result = values[0] / values[1] if values and values[1] != 0 else None
    return build_metric("quality.fcf_conversion.v1", as_of=as_of, inputs=facts, result=result, unit="ratio")
