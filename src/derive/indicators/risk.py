"""Negative risk indicators and configured threshold checks."""

from __future__ import annotations

from datetime import date

from src.derive.base import DerivedMetric, InputFact, build_metric, require_numbers


def net_debt_ebitda(net_debt: InputFact, ebitda: InputFact, *, as_of: date) -> DerivedMetric:
    facts = (net_debt, ebitda)
    values = require_numbers(facts)
    result = values[0] / values[1] if values and values[1] > 0 else None
    return build_metric("risk.net_debt_ebitda.v1", as_of=as_of, inputs=facts, result=result, unit="x")


def dilution_12m(shares_start: InputFact, shares_end: InputFact, *, as_of: date) -> DerivedMetric:
    facts = (shares_start, shares_end)
    values = require_numbers(facts)
    result = values[1] / values[0] - 1 if values and values[0] > 0 else None
    return build_metric("risk.dilution_12m.v1", as_of=as_of, inputs=facts, result=result, unit="ratio")


def liquidity_floor(turnover: InputFact, *, as_of: date, threshold: float) -> DerivedMetric:
    if threshold <= 0:
        raise ValueError("liquidity threshold must be positive")
    result = None if turnover.value.value is None else float(turnover.value.value < threshold)
    return build_metric(
        "risk.liquidity_floor.v1",
        as_of=as_of,
        inputs=(turnover,),
        result=result,
        unit="flag",
        metadata={"threshold": threshold},
    )


def cash_runway_months(
    cash: InputFact,
    average_quarterly_operating_outflow: InputFact,
    *,
    as_of: date,
) -> DerivedMetric:
    facts = (cash, average_quarterly_operating_outflow)
    values = require_numbers(facts)
    result = values[0] / values[1] * 3 if values and values[1] > 0 else None
    return build_metric("risk.cash_runway_months.v1", as_of=as_of, inputs=facts, result=result, unit="months")


def audit_flag(flag: InputFact, *, as_of: date) -> DerivedMetric:
    value = flag.value.value
    result = None if value is None else float(bool(value))
    return build_metric("risk.audit_flag.v1", as_of=as_of, inputs=(flag,), result=result, unit="flag")


def lockup_expiry(days_to_expiry: InputFact, *, as_of: date, warning_days: int) -> DerivedMetric:
    if warning_days < 0:
        raise ValueError("warning_days cannot be negative")
    value = days_to_expiry.value.value
    result = None if value is None else float(0 <= value <= warning_days)
    return build_metric(
        "risk.lockup_expiry.v1",
        as_of=as_of,
        inputs=(days_to_expiry,),
        result=result,
        unit="flag",
        metadata={"warning_days": warning_days},
    )
