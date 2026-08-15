"""Reusable gate contract, checks, actions, and human-confirmation behavior."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from enum import StrEnum
from typing import Any, Callable, Mapping, Sequence

from src.core.failure import FailureClass
from src.core.value import Value


class GateAction(StrEnum):
    """The only three permitted failure actions."""

    BLOCK = "BLOCK"
    DEGRADE = "DEGRADE"
    FLAG = "FLAG"


@dataclass(frozen=True, slots=True)
class ContractField:
    """One required input field and its accepted runtime types."""

    name: str
    expected_types: tuple[type, ...]
    required: bool = True
    allow_none: bool = False

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("contract field name is required")
        if not self.expected_types or not all(isinstance(item, type) for item in self.expected_types):
            raise TypeError("expected_types must contain at least one type")

    @property
    def type_names(self) -> tuple[str, ...]:
        return tuple(item.__name__ for item in self.expected_types)


@dataclass(frozen=True, slots=True)
class CheckResult:
    """Traceable outcome for one independently named validation rule."""

    name: str
    passed: bool
    detail: str
    matched_items: tuple[str, ...] = ()
    failure_class: FailureClass = FailureClass.DATA_AVAILABLE

    def __post_init__(self) -> None:
        if not self.name.strip() or not self.detail.strip():
            raise ValueError("check name and detail are required")
        if self.passed and self.failure_class is not FailureClass.DATA_AVAILABLE:
            raise ValueError("a passing check must use DATA_AVAILABLE")
        if not self.passed and self.failure_class is FailureClass.DATA_AVAILABLE:
            raise ValueError("a failing check must use a failure classification")

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "passed": self.passed,
            "detail": self.detail,
            "matched_items": list(self.matched_items),
            "failure_class": self.failure_class.value,
        }


CheckEvaluator = Callable[[Sequence[Mapping[str, Any]]], CheckResult]


@dataclass(frozen=True, slots=True)
class GateCheck:
    """A named evaluator kept separate so every rule is independently traceable."""

    name: str
    description: str
    evaluator: CheckEvaluator

    def __post_init__(self) -> None:
        if not self.name.strip() or not self.description.strip():
            raise ValueError("check name and description are required")
        if not callable(self.evaluator):
            raise TypeError("evaluator must be callable")

    def evaluate(self, items: Sequence[Mapping[str, Any]]) -> CheckResult:
        try:
            result = self.evaluator(items)
        except Exception as exc:
            return CheckResult(
                name=self.name,
                passed=False,
                detail=f"evaluator raised {type(exc).__name__}: {exc}",
                failure_class=FailureClass.DATA_UNAVAILABLE,
            )
        if not isinstance(result, CheckResult):
            raise TypeError(f"gate check {self.name} must return CheckResult")
        if result.name != self.name:
            raise ValueError(f"gate check returned name {result.name!r}; expected {self.name!r}")
        return result


@dataclass(frozen=True, slots=True)
class GateContract:
    """Input contract evaluated before domain-specific gate checks."""

    fields: tuple[ContractField, ...]

    def __post_init__(self) -> None:
        names = [item.name for item in self.fields]
        if not self.fields or len(names) != len(set(names)):
            raise ValueError("contract requires unique fields")

    def validate(self, items: Sequence[Mapping[str, Any]]) -> list[CheckResult]:
        results = []
        for contract_field in self.fields:
            missing: list[str] = []
            invalid: list[str] = []
            for index, item in enumerate(items):
                identifier = str(item.get("ticker") or item.get("id") or index)
                if contract_field.name not in item:
                    if contract_field.required:
                        missing.append(identifier)
                    continue
                value = item[contract_field.name]
                if value is None and contract_field.allow_none:
                    continue
                if value is None or not isinstance(value, contract_field.expected_types):
                    invalid.append(identifier)
            passed = not missing and not invalid
            detail = (
                f"field {contract_field.name} satisfied for {len(items)} item(s)"
                if passed
                else f"field {contract_field.name}: missing={len(missing)}, invalid_type={len(invalid)}"
            )
            results.append(CheckResult(
                name=f"contract.{contract_field.name}",
                passed=passed,
                detail=detail,
                matched_items=tuple(missing + invalid),
                failure_class=(
                    FailureClass.DATA_AVAILABLE if passed
                    else FailureClass.DATA_UNAVAILABLE if missing
                    else FailureClass.SYMBOL_INVALID
                ),
            ))
        return results

    def to_dict(self) -> dict[str, Any]:
        return {
            "fields": [
                {
                    "name": item.name,
                    "expected_types": list(item.type_names),
                    "required": item.required,
                    "allow_none": item.allow_none,
                }
                for item in self.fields
            ]
        }


@dataclass(frozen=True, slots=True)
class GateResult:
    """Immutable audit result produced every time a gate runs."""

    gate_id: str
    gate_version: str
    executed_at: datetime
    input_summary: Mapping[str, Any]
    contract: Mapping[str, Any]
    checks: tuple[CheckResult, ...]
    configured_failure_action: GateAction
    action_taken: GateAction | None
    requires_human: bool
    awaiting_human: bool
    confirmed_by: str | None
    may_proceed: bool

    @property
    def checks_passed(self) -> bool:
        return all(item.passed for item in self.checks)

    @property
    def failure_counts(self) -> dict[str, int]:
        counts = Counter(item.failure_class.value for item in self.checks if not item.passed)
        return {item.value: counts.get(item.value, 0) for item in FailureClass}

    def to_dict(self) -> dict[str, Any]:
        return {
            "gate_id": self.gate_id,
            "gate_version": self.gate_version,
            "executed_at": self.executed_at.isoformat(),
            "input_summary": dict(self.input_summary),
            "contract": dict(self.contract),
            "checks": [item.to_dict() for item in self.checks],
            "failure_counts": self.failure_counts,
            "checks_passed": self.checks_passed,
            "configured_failure_action": self.configured_failure_action.value,
            "action_taken": self.action_taken.value if self.action_taken else None,
            "requires_human": self.requires_human,
            "awaiting_human": self.awaiting_human,
            "confirmed_by": self.confirmed_by,
            "may_proceed": self.may_proceed,
        }


@dataclass(slots=True)
class Gate:
    """A complete gate: contract, checks, failure action, and human requirement."""

    gate_id: str
    version: str
    contract: GateContract
    checks: tuple[GateCheck, ...]
    on_failure: GateAction
    requires_human: bool

    def __post_init__(self) -> None:
        if not self.gate_id.strip() or not self.version.strip():
            raise ValueError("gate_id and version are required")
        names = [item.name for item in self.checks]
        if not self.checks or len(names) != len(set(names)):
            raise ValueError("gate requires uniquely named checks")

    def run(
        self,
        items: Sequence[Mapping[str, Any]],
        *,
        confirmed_by: str | None = None,
        executed_at: datetime | None = None,
    ) -> GateResult:
        if isinstance(items, (str, bytes)) or not isinstance(items, Sequence):
            raise TypeError("gate input must be a sequence of mappings")
        if any(not isinstance(item, Mapping) for item in items):
            raise TypeError("each gate input item must be a mapping")
        if confirmed_by is not None and not confirmed_by.strip():
            raise ValueError("confirmed_by must be non-empty when provided")

        contract_results = self.contract.validate(items)
        check_results = [item.evaluate(items) for item in self.checks]
        results = tuple(contract_results + check_results)
        failed = any(not item.passed for item in results)
        awaiting_human = self.requires_human and confirmed_by is None
        action_taken = self.on_failure if failed else GateAction.BLOCK if awaiting_human else None
        may_proceed = not awaiting_human and (not failed or self.on_failure is not GateAction.BLOCK)
        return GateResult(
            gate_id=self.gate_id,
            gate_version=self.version,
            executed_at=executed_at or datetime.now(timezone.utc),
            input_summary=_summarize_input(items),
            contract=self.contract.to_dict(),
            checks=results,
            configured_failure_action=self.on_failure,
            action_taken=action_taken,
            requires_human=self.requires_human,
            awaiting_human=awaiting_human,
            confirmed_by=confirmed_by,
            may_proceed=may_proceed,
        )


def _summarize_input(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    sources: set[str] = set()
    dates: list[date] = []
    for item in items:
        for value in item.values():
            if isinstance(value, Value):
                sources.add(value.source)
                dates.append(value.as_of)
        source = item.get("source")
        as_of = item.get("as_of")
        if isinstance(source, str) and source:
            sources.add(source)
        if isinstance(as_of, date) and not isinstance(as_of, datetime):
            dates.append(as_of)
    return {
        "item_count": len(items),
        "sources": sorted(sources),
        "time_range": {
            "start": min(dates).isoformat() if dates else None,
            "end": max(dates).isoformat() if dates else None,
        },
    }
