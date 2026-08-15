import hashlib
import inspect
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.core.failure import FailureClass
from src.gates.base import (
    CheckResult,
    ContractField,
    Gate,
    GateAction,
    GateCheck,
    GateContract,
)
from src.gates.report import GateReportWriter


def make_gate(
    action: GateAction,
    report_root: Path,
    *,
    passed: bool = False,
    requires_human: bool = False,
    evaluator_error: bool = False,
) -> Gate:
    def evaluator(_items):
        if evaluator_error:
            raise RuntimeError("synthetic checker bug")
        return CheckResult(
            name="demo.rule",
            passed=passed,
            detail="synthetic pass" if passed else "synthetic failure",
            matched_items=() if passed else ("TEST",),
            failure_class=FailureClass.DATA_AVAILABLE if passed else FailureClass.DATA_UNAVAILABLE,
        )

    return Gate(
        gate_id="GATE-DEMO",
        version="1.0",
        contract=GateContract((ContractField("ticker", (str,)),)),
        checks=(GateCheck("demo.rule", "Synthetic rule for framework verification", evaluator),),
        on_failure=action,
        requires_human=requires_human,
        report_root=report_root,
    )


@pytest.mark.parametrize(
    ("action", "may_proceed"),
    [(GateAction.BLOCK, False), (GateAction.DEGRADE, True), (GateAction.FLAG, True)],
)
def test_gate_runs_all_three_failure_actions(action, may_proceed, tmp_path):
    result = make_gate(action, tmp_path).run([{"ticker": "TEST"}])
    assert result.action_taken is action
    assert result.may_proceed is may_proceed
    assert not result.checks_passed
    assert result.failure_counts["DATA_UNAVAILABLE"] == 1


def test_intentionally_failing_gate_blocks_pipeline(tmp_path):
    result = make_gate(GateAction.BLOCK, tmp_path).run([{"ticker": "TEST"}])
    assert result.action_taken is GateAction.BLOCK
    assert result.may_proceed is False


def test_run_cannot_accept_confirmation(tmp_path):
    gate = make_gate(GateAction.BLOCK, tmp_path, passed=True, requires_human=True)
    assert "confirmed_by" not in inspect.signature(gate.run).parameters
    with pytest.raises(TypeError):
        gate.run([{"ticker": "TEST"}], confirmed_by="reviewer")


def test_human_gate_waits_then_confirms_persisted_report(tmp_path):
    gate = make_gate(GateAction.BLOCK, tmp_path, passed=True, requires_human=True)
    pending = gate.run(
        [{"ticker": "TEST"}],
        executed_at=datetime(2026, 8, 15, 12, tzinfo=timezone.utc),
    )
    approved = gate.confirm(
        pending.report_id,
        confirmed_by="reviewer",
        confirmed_at=datetime(2026, 8, 15, 12, 5, tzinfo=timezone.utc),
    )
    assert pending.awaiting_human and not pending.may_proceed
    assert pending.action_taken is GateAction.BLOCK
    assert not approved.awaiting_human and approved.may_proceed
    assert approved.action_taken is None
    assert approved.confirmed_by == "reviewer"


def test_unpersisted_report_cannot_be_confirmed(tmp_path):
    gate = make_gate(GateAction.BLOCK, tmp_path, passed=True, requires_human=True)
    with pytest.raises(FileNotFoundError):
        gate.confirm(
            "GATE-DEMO-missing",
            confirmed_by="reviewer",
            confirmed_at=datetime(2026, 8, 15, 12, tzinfo=timezone.utc),
        )


def test_confirmation_is_additive_and_duplicate_is_rejected(tmp_path):
    gate = make_gate(GateAction.BLOCK, tmp_path, passed=True, requires_human=True)
    pending = gate.run(
        [{"ticker": "TEST"}],
        executed_at=datetime(2026, 8, 15, 12, tzinfo=timezone.utc),
    )
    writer = GateReportWriter(tmp_path)
    report_paths = writer.report_paths(pending.gate_id, pending.report_id)
    before = {
        "json": hashlib.sha256(report_paths.json_path.read_bytes()).hexdigest(),
        "markdown": hashlib.sha256(report_paths.markdown_path.read_bytes()).hexdigest(),
    }

    gate.confirm(
        pending.report_id,
        confirmed_by="reviewer",
        confirmed_at=datetime(2026, 8, 15, 12, 5, tzinfo=timezone.utc),
    )
    after = {
        "json": hashlib.sha256(report_paths.json_path.read_bytes()).hexdigest(),
        "markdown": hashlib.sha256(report_paths.markdown_path.read_bytes()).hexdigest(),
    }
    confirmation_paths = writer.confirmation_paths(pending.gate_id, pending.report_id)

    assert before == after
    assert confirmation_paths.json_path.is_file()
    assert confirmation_paths.markdown_path.is_file()
    with pytest.raises(FileExistsError):
        gate.confirm(
            pending.report_id,
            confirmed_by="second reviewer",
            confirmed_at=datetime(2026, 8, 15, 12, 10, tzinfo=timezone.utc),
        )


def test_contract_failure_is_named_and_traceable(tmp_path):
    result = make_gate(GateAction.BLOCK, tmp_path, passed=True).run([{"ticker": 123}])
    contract = next(item for item in result.checks if item.name == "contract.ticker")
    assert not contract.passed
    assert contract.matched_items == ("123",)
    assert contract.failure_class is FailureClass.SYMBOL_INVALID
    assert not result.may_proceed


def test_checker_exception_is_not_reported_as_missing_data(tmp_path):
    result = make_gate(
        GateAction.BLOCK,
        tmp_path,
        evaluator_error=True,
    ).run([{"ticker": "TEST"}])
    check = next(item for item in result.checks if item.name == "demo.rule")
    assert check.failure_class is FailureClass.CHECK_ERROR
    assert result.failure_counts["CHECK_ERROR"] == 1
    assert result.failure_counts["DATA_UNAVAILABLE"] == 0


def test_run_persists_equivalent_json_and_readable_markdown(tmp_path):
    result = make_gate(GateAction.FLAG, tmp_path).run(
        [{"ticker": "TEST", "source": "synthetic", "as_of": datetime(2026, 8, 15).date()}],
        executed_at=datetime(2026, 8, 15, 12, tzinfo=timezone.utc),
    )
    paths = GateReportWriter(tmp_path).report_paths(result.gate_id, result.report_id)
    payload = json.loads(paths.json_path.read_text(encoding="utf-8"))
    markdown = paths.markdown_path.read_text(encoding="utf-8")
    failure_section = markdown.split("## Failure Classification", 1)[1].split(
        "## Human Confirmation", 1
    )[0]

    assert payload["gate_id"] == "GATE-DEMO"
    assert payload["action_taken"] == "FLAG"
    assert payload["passed_checks"] == 1
    assert payload["total_checks"] == 2
    assert "DATA_AVAILABLE" not in payload["failure_counts"]
    assert "Passed checks: 1 / 2" in markdown
    assert "DATA_AVAILABLE" not in failure_section
    assert paths.json_path.stat().st_size > 0
    assert paths.markdown_path.stat().st_size > 0
