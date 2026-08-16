"""Provenance-preserving result types shared by all L2 calculations."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Iterable, Mapping

from src.core.value import Tier, Value


@dataclass(frozen=True, slots=True)
class InputFact:
    field: str
    value: Value

    def __post_init__(self) -> None:
        if not self.field.strip():
            raise ValueError("input field is required")
        if not isinstance(self.value, Value):
            raise TypeError("input fact value must be a Value")


@dataclass(frozen=True, slots=True)
class DerivedMetric:
    method_id: str
    value: Value
    inputs: tuple[InputFact, ...]
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.method_id.strip() or self.value.method != self.method_id:
            raise ValueError("derived method identity must match Value.method")
        if not self.inputs:
            raise ValueError("derived metrics require at least one input")


def build_metric(
    method_id: str,
    *,
    as_of: date,
    inputs: Iterable[InputFact],
    result: float | None,
    unit: str | None = None,
    currency: str | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> DerivedMetric:
    facts = tuple(inputs)
    if not facts:
        raise ValueError("derived metrics require at least one input")
    future = [item.field for item in facts if item.value.as_of > as_of]
    if future:
        raise ValueError(f"future inputs violate PIT: {future}")
    fetched = max(item.value.fetched for item in facts)
    worst_tier = max((item.value.tier for item in facts), key=lambda item: int(item.value[1:]))
    return DerivedMetric(
        method_id=method_id,
        value=Value(
            value=result,
            source=f"derived:{method_id}",
            tier=Tier(worst_tier),
            as_of=as_of,
            fetched=fetched,
            method=method_id,
            currency=currency,
            unit=unit,
        ),
        inputs=facts,
        metadata=dict(metadata or {}),
    )


def require_numbers(facts: Iterable[InputFact]) -> list[float] | None:
    output: list[float] = []
    for item in facts:
        if item.value.value is None:
            return None
        output.append(float(item.value.value))
    return output
