import json
from datetime import datetime, timezone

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


def make_gate(action: GateAction, *, passed: bool = False, requires_human: bool = False) -> Gate:
    def evaluator(_items):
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
    )


@pytest.mark.parametrize(
    ("action", "may_proceed"),
    [(GateAction.BLOCK, False), (GateAction.DEGRADE, True), (GateAction.FLAG, True)],
)
def test_gate_runs_all_three_failure_actions(action, may_proceed):
    result = make_gate(action).run([{"ticker": "TEST"}])
    assert result.action_taken is action
    assert result.may_proceed is may_proceed
    assert not result.checks_passed
    assert result.failure_counts["DATA_UNAVAILABLE"] == 1


def test_intentionally_failing_gate_blocks_pipeline():
    result = make_gate(GateAction.BLOCK).run([{"ticker": "TEST"}])
    assert result.action_taken is GateAction.BLOCK
    assert result.may_proceed is False


def test_human_gate_waits_even_when_checks_pass():
    gate = make_gate(GateAction.BLOCK, passed=True, requires_human=True)
    pending = gate.run([{"ticker": "TEST"}])
    approved = gate.run([{"ticker": "TEST"}], confirmed_by="reviewer")
    assert pending.awaiting_human and not pending.may_proceed
    assert pending.action_taken is GateAction.BLOCK
    assert not approved.awaiting_human and approved.may_proceed
    assert approved.action_taken is None


def test_contract_failure_is_named_and_traceable():
    result = make_gate(GateAction.BLOCK, passed=True).run([{"ticker": 123}])
    contract = next(item for item in result.checks if item.name == "contract.ticker")
    assert not contract.passed
    assert contract.matched_items == ("123",)
    assert contract.failure_class is FailureClass.SYMBOL_INVALID
    assert not result.may_proceed


def test_report_writer_outputs_equivalent_json_and_markdown(tmp_path):
    result = make_gate(GateAction.FLAG).run(
        [{"ticker": "TEST", "source": "synthetic", "as_of": datetime(2026, 8, 15).date()}],
        executed_at=datetime(2026, 8, 15, 12, tzinfo=timezone.utc),
    )
    paths = GateReportWriter(tmp_path).write(
        result, timestamp=datetime(2026, 8, 15, 12, 1, tzinfo=timezone.utc)
    )
    payload = json.loads(paths.json_path.read_text(encoding="utf-8"))
    markdown = paths.markdown_path.read_text(encoding="utf-8")
    assert payload["gate_id"] == "GATE-DEMO"
    assert payload["action_taken"] == "FLAG"
    assert "demo.rule" in markdown
    assert "DATA_UNAVAILABLE" in markdown
    assert paths.json_path.stat().st_size > 0
    assert paths.markdown_path.stat().st_size > 0
