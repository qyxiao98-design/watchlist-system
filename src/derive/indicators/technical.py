"""Technical indicators calculated only from adjusted price Value inputs."""

from __future__ import annotations

from datetime import date
from math import sqrt
from typing import Iterable

import numpy as np

from src.derive.base import DerivedMetric, InputFact, build_metric, require_numbers


def momentum_12_1(prices: Iterable[InputFact], *, as_of: date, skip_days: int = 21) -> DerivedMetric:
    facts = tuple(prices)
    values = require_numbers(facts)
    result = None
    if values and len(values) >= 252 and values[-252] > 0 and values[-skip_days - 1] > 0:
        result = values[-skip_days - 1] / values[-252] - 1
    return build_metric(
        "technical.momentum_12_1.v1",
        as_of=as_of,
        inputs=facts,
        result=result,
        unit="return",
        metadata={"required_days": 252, "skip_days": skip_days, "adjustment": "qfq"},
    )


def residual_momentum(
    asset_returns: Iterable[InputFact],
    benchmark_returns: Iterable[InputFact],
    *,
    as_of: date,
) -> DerivedMetric:
    asset = tuple(asset_returns)
    benchmark = tuple(benchmark_returns)
    facts = asset + benchmark
    a_values = require_numbers(asset)
    b_values = require_numbers(benchmark)
    result = None
    beta = None
    if a_values and b_values and len(a_values) == len(b_values) and len(a_values) >= 30:
        x = np.asarray(b_values, dtype=float)
        y = np.asarray(a_values, dtype=float)
        beta = float(np.cov(y, x, ddof=0)[0, 1] / np.var(x)) if np.var(x) > 0 else 0.0
        residuals = y - beta * x
        volatility = float(np.std(residuals))
        if volatility > 0:
            result = float(np.sum(residuals) / (volatility * sqrt(len(residuals))))
    return build_metric(
        "technical.residual_momentum.v1",
        as_of=as_of,
        inputs=facts,
        result=result,
        unit="risk_adjusted_return",
        metadata={"beta": beta, "adjustment": "qfq"},
    )


def relative_strength_30d(
    asset_prices: Iterable[InputFact],
    benchmark_prices: Iterable[InputFact],
    *,
    as_of: date,
) -> DerivedMetric:
    asset = tuple(asset_prices)
    benchmark = tuple(benchmark_prices)
    facts = asset + benchmark
    a_values = require_numbers(asset)
    b_values = require_numbers(benchmark)
    result = None
    if a_values and b_values and len(a_values) >= 30 and len(b_values) >= 30:
        if a_values[-30] > 0 and b_values[-30] > 0:
            result = (a_values[-1] / a_values[-30]) - (b_values[-1] / b_values[-30])
    return build_metric(
        "technical.relative_strength_30d.v1",
        as_of=as_of,
        inputs=facts,
        result=result,
        unit="excess_return",
        metadata={"required_days": 30, "adjustment": "qfq"},
    )


def distance_to_52w_high(prices: Iterable[InputFact], *, as_of: date) -> DerivedMetric:
    facts = tuple(prices)
    values = require_numbers(facts)
    result = None
    if values:
        window = values[-252:]
        high = max(window)
        result = values[-1] / high - 1 if high > 0 else None
    return build_metric(
        "technical.dist_52w_high.v1",
        as_of=as_of,
        inputs=facts,
        result=result,
        unit="ratio",
        metadata={"window_days": min(len(facts), 252), "adjustment": "qfq"},
    )


def crowding(
    factor_returns: Iterable[InputFact],
    contribution_shares: Iterable[InputFact],
    *,
    as_of: date,
) -> DerivedMetric:
    returns = tuple(factor_returns)
    shares = tuple(contribution_shares)
    facts = returns + shares
    r_values = require_numbers(returns)
    s_values = require_numbers(shares)
    result = None
    if r_values and s_values and len(r_values) >= 60:
        momentum = sum(r_values[-60:])
        concentration = max(s_values)
        result = momentum + concentration
    return build_metric(
        "technical.crowding.v1",
        as_of=as_of,
        inputs=facts,
        result=result,
        unit="crowding_index",
        metadata={"required_days": 60, "components": ["factor_momentum", "return_concentration"]},
    )
