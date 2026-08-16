"""Reusable gate contract, checks, actions, and human-confirmation behavior."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from uuid import uuid4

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
    failure_action: GateAction | None = None

    def __post_init__(self) -> None:
        if not self.name.strip() or not self.detail.strip():
            raise ValueError("check name and detail are required")
        if self.passed and self.failure_class is not FailureClass.DATA_AVAILABLE:
            raise ValueError("a passing check must use DATA_AVAILABLE")
        if self.passed and self.failure_action is not None:
            raise ValueError("a passing check cannot carry a failure action")
        if not self.passed and self.failure_class is FailureClass.DATA_AVAILABLE:
            raise ValueError("a failing check must use a failure classification")

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "passed": self.passed,
            "detail": self.detail,
            "matched_items": list(self.matched_items),
            "failure_class": self.failure_class.value,
            "failure_action": self.failure_action.value if self.failure_action else None,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> CheckResult:
        return cls(
            name=str(payload["name"]),
            passed=bool(payload["passed"]),
            detail=str(payload["detail"]),
            matched_items=tuple(str(item) for item in payload.get("matched_items", ())),
            failure_class=FailureClass(str(payload["failure_class"])),
            failure_action=(
                GateAction(str(payload["failure_action"]))
                if payload.get("failure_action") else None
            ),
        )


CheckEvaluator = Callable[[Sequence[Mapping[str, Any]]], CheckResult]


@dataclass(frozen=True, slots=True)
class GateCheck:
    """A named evaluator kept separate so every rule is independently traceable."""

    name: str
    description: str
    evaluator: CheckEvaluator
    on_failure: GateAction | None = None

    def __post_init__(self) -> None:
        if not self.name.strip() or not self.description.strip():
            raise ValueError("check name and description are required")
        if not callable(self.evaluator):
            raise TypeError("evaluator must be callable")

    def evaluate(self, items: Sequence[Mapping[str, Any]]) -> CheckResult:
        try:
            result = self.evaluator(items)
            if not isinstance(result, CheckResult):
                raise TypeError(f"gate check {self.name} must return CheckResult")
            if result.name != self.name:
                raise ValueError(f"gate check returned name {result.name!r}; expected {self.name!r}")
        except Exception as exc:
            return CheckResult(
                name=self.name,
                passed=False,
                detail=f"evaluator raised {type(exc).__name__}: {exc}",
                failure_class=FailureClass.CHECK_ERROR,
                failure_action=self.on_failure,
            )
        if not result.passed and result.failure_action is None and self.on_failure is not None:
            result = replace(result, failure_action=self.on_failure)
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

    report_id: str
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
    confirmed_at: datetime | None
    may_proceed: bool

    def __post_init__(self) -> None:
        if not self.report_id.strip() or not self.gate_id.strip() or not self.gate_version.strip():
            raise ValueError("report_id, gate_id, and gate_version are required")
        if self.executed_at.tzinfo is None:
            raise ValueError("executed_at must be timezone-aware")
        if (self.confirmed_by is None) != (self.confirmed_at is None):
            raise ValueError("confirmed_by and confirmed_at must be set together")
        if self.confirmed_at is not None and self.confirmed_at.tzinfo is None:
            raise ValueError("confirmed_at must be timezone-aware")

    @property
    def checks_passed(self) -> bool:
        return all(item.passed for item in self.checks)

    @property
    def failure_counts(self) -> dict[str, int]:
        counts = Counter(item.failure_class.value for item in self.checks if not item.passed)
        return {
            item.value: counts.get(item.value, 0)
            for item in FailureClass
            if item is not FailureClass.DATA_AVAILABLE
        }

    @property
    def passed_checks(self) -> int:
        return sum(item.passed for item in self.checks)

    @property
    def total_checks(self) -> int:
        return len(self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_id": self.report_id,
            "gate_id": self.gate_id,
            "gate_version": self.gate_version,
            "executed_at": self.executed_at.isoformat(),
            "input_summary": dict(self.input_summary),
            "contract": dict(self.contract),
            "checks": [item.to_dict() for item in self.checks],
            "failure_counts": self.failure_counts,
            "checks_passed": self.checks_passed,
            "passed_checks": self.passed_checks,
            "total_checks": self.total_checks,
            "configured_failure_action": self.configured_failure_action.value,
            "action_taken": self.action_taken.value if self.action_taken else None,
            "requires_human": self.requires_human,
            "awaiting_human": self.awaiting_human,
            "confirmed_by": self.confirmed_by,
            "confirmed_at": self.confirmed_at.isoformat() if self.confirmed_at else None,
            "may_proceed": self.may_proceed,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> GateResult:
        confirmed_at = payload.get("confirmed_at")
        return cls(
            report_id=str(payload["report_id"]),
            gate_id=str(payload["gate_id"]),
            gate_version=str(payload["gate_version"]),
            executed_at=datetime.fromisoformat(str(payload["executed_at"])),
            input_summary=dict(payload["input_summary"]),
            contract=dict(payload["contract"]),
            checks=tuple(CheckResult.from_dict(item) for item in payload["checks"]),
            configured_failure_action=GateAction(str(payload["configured_failure_action"])),
            action_taken=(
                GateAction(str(payload["action_taken"]))
                if payload.get("action_taken") is not None
                else None
            ),
            requires_human=bool(payload["requires_human"]),
            awaiting_human=bool(payload["awaiting_human"]),
            confirmed_by=(str(payload["confirmed_by"]) if payload.get("confirmed_by") else None),
            confirmed_at=datetime.fromisoformat(str(confirmed_at)) if confirmed_at else None,
            may_proceed=bool(payload["may_proceed"]),
        )


@dataclass(slots=True)
class Gate:
    """A complete gate: contract, checks, failure action, and human requirement."""

    gate_id: str
    version: str
    contract: GateContract
    checks: tuple[GateCheck, ...]
    on_failure: GateAction
    requires_human: bool
    report_root: Path | str = Path("docs/gates")

    def __post_init__(self) -> None:
        if not self.gate_id.strip() or not self.version.strip():
            raise ValueError("gate_id and version are required")
        if Path(self.gate_id).name != self.gate_id:
            raise ValueError("gate_id must be a single safe path segment")
        names = [item.name for item in self.checks]
        if not self.checks or len(names) != len(set(names)):
            raise ValueError("gate requires uniquely named checks")
        self.report_root = Path(self.report_root)

    def run(
        self,
        items: Sequence[Mapping[str, Any]],
        *,
        executed_at: datetime | None = None,
    ) -> GateResult:
        if isinstance(items, (str, bytes)) or not isinstance(items, Sequence):
            raise TypeError("gate input must be a sequence of mappings")
        if any(not isinstance(item, Mapping) for item in items):
            raise TypeError("each gate input item must be a mapping")
        execution_time = executed_at or datetime.now(timezone.utc)
        if execution_time.tzinfo is None:
            raise ValueError("executed_at must be timezone-aware")

        contract_results = self.contract.validate(items)
        check_results = [item.evaluate(items) for item in self.checks]
        results = tuple(contract_results + check_results)
        failed = any(not item.passed for item in results)
        awaiting_human = self.requires_human
        failure_actions = [
            item.failure_action or self.on_failure for item in results if not item.passed
        ]
        action_taken = (
            _strongest_action(failure_actions)
            if failed else GateAction.BLOCK if awaiting_human else None
        )
        may_proceed = not awaiting_human and action_taken is not GateAction.BLOCK
        result = GateResult(
            report_id=_new_report_id(self.gate_id, execution_time),
            gate_id=self.gate_id,
            gate_version=self.version,
            executed_at=execution_time,
            input_summary=_summarize_input(items),
            contract=self.contract.to_dict(),
            checks=results,
            configured_failure_action=self.on_failure,
            action_taken=action_taken,
            requires_human=self.requires_human,
            awaiting_human=awaiting_human,
            confirmed_by=None,
            confirmed_at=None,
            may_proceed=may_proceed,
        )
        from src.gates.report import GateReportWriter

        GateReportWriter(self.report_root).write(result)
        return result

    def confirm(
        self,
        report_id: str,
        *,
        confirmed_by: str,
        confirmed_at: datetime,
    ) -> GateResult:
        """Confirm an existing immutable report and append a separate audit record."""

        if not report_id.strip():
            raise ValueError("report_id is required")
        if Path(report_id).name != report_id:
            raise ValueError("report_id must be a single safe path segment")
        if not confirmed_by.strip():
            raise ValueError("confirmed_by is required")
        if confirmed_at.tzinfo is None:
            raise ValueError("confirmed_at must be timezone-aware")

        from src.gates.report import GateReportWriter

        writer = GateReportWriter(self.report_root)
        original = writer.load(self.gate_id, report_id)
        if not original.requires_human:
            raise ValueError("this report does not require human confirmation")
        if confirmed_at < original.executed_at:
            raise ValueError("confirmed_at cannot precede report execution")
        if writer.confirmation_exists(self.gate_id, report_id):
            raise FileExistsError(f"report {report_id} has already been confirmed")

        failed = not original.checks_passed
        failure_actions = [
            item.failure_action or original.configured_failure_action
            for item in original.checks if not item.passed
        ]
        action_taken = _strongest_action(failure_actions) if failed else None
        confirmed = replace(
            original,
            action_taken=action_taken,
            awaiting_human=False,
            confirmed_by=confirmed_by,
            confirmed_at=confirmed_at,
            may_proceed=(
                not failed or action_taken is not GateAction.BLOCK
            ),
        )
        writer.write_confirmation(original, confirmed)
        return confirmed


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


def _new_report_id(gate_id: str, executed_at: datetime) -> str:
    stamp = executed_at.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    return f"{gate_id}-{stamp}-{uuid4().hex[:12]}"


def _strongest_action(actions: Sequence[GateAction]) -> GateAction:
    """Return the most restrictive action represented in a failed check set."""

    order = {GateAction.FLAG: 1, GateAction.DEGRADE: 2, GateAction.BLOCK: 3}
    return max(actions, key=order.__getitem__)
