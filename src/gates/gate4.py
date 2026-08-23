"""GATE-4 enforces Part 4A AI, baseline, labeling, and PIT boundaries."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Callable, Sequence

from src.core.failure import FailureClass
from src.gates.base import (
    CheckResult,
    ContractField,
    Gate,
    GateAction,
    GateCheck,
    GateContract,
    GateResult,
)


class EarningsAssumptionGate:
    def __init__(self, report_root: Path | str = Path("docs/gates")) -> None:
        self.report_root = Path(report_root)

    def run(
        self,
        records: Sequence[dict],
        *,
        executed_at: datetime | None = None,
    ) -> GateResult:
        return self._gate(records).run(records, executed_at=executed_at)

    def confirm(
        self,
        report_id: str,
        *,
        confirmed_by: str,
        confirmed_at: datetime,
    ) -> GateResult:
        return self._gate(()).confirm(
            report_id,
            confirmed_by=confirmed_by,
            confirmed_at=confirmed_at,
        )

    def _gate(self, records: Sequence[dict]) -> Gate:
        return Gate(
            gate_id="GATE-4",
            version="1.0",
            contract=GateContract((
                ContractField("ticker", (str,)),
                ContractField("market", (str,)),
                ContractField("market_version", (str,)),
                ContractField("baseline_available", (bool,)),
                ContractField("beat_label", (str,), allow_none=True),
                ContractField("beat_determined_by", (str,)),
                ContractField("ai_generated", (bool,)),
                ContractField("ai_draft", (bool,)),
                ContractField("ai_number_traceable", (bool,)),
                ContractField("ai_confirmed_by", (str,), allow_none=True),
                ContractField("disclosure_date", (date,)),
                ContractField("used_on", (date,)),
                ContractField("guidance_direction", (str,), allow_none=True),
                ContractField("guidance_human_confirmed", (bool,)),
            )),
            checks=(
                _rule(
                    "earnings.number_traceable",
                    records,
                    lambda row: not row["ai_generated"] or row["ai_number_traceable"],
                    GateAction.BLOCK,
                    "AI summary number not exactly traceable to source text",
                ),
                _rule(
                    "earnings.beat_by_rule_not_ai",
                    records,
                    lambda row: row["beat_label"] is None or row["beat_determined_by"] == "RULE_ENGINE",
                    GateAction.BLOCK,
                    "beat/miss conclusion was not produced by the deterministic rule engine",
                ),
                _rule(
                    "earnings.no_baseline_no_beat",
                    records,
                    lambda row: row["beat_label"] is None
                    or (
                        row["baseline_available"]
                        and row["market_version"] == "完整"
                    ),
                    GateAction.BLOCK,
                    "beat/miss conclusion exists without a consensus baseline or in degraded mode",
                ),
                _rule(
                    "earnings.market_tier_labeled",
                    records,
                    lambda row: row["market_version"] in {"完整", "降级"}
                    and (row["market"] != "CN" or row["market_version"] == "降级"),
                    GateAction.BLOCK,
                    "market version missing, invalid, or CN incorrectly labeled as full",
                ),
                _rule(
                    "earnings.ai_draft_flagged",
                    records,
                    lambda row: not row["ai_generated"]
                    or row["ai_draft"]
                    or bool(row["ai_confirmed_by"]),
                    GateAction.BLOCK,
                    "AI content is neither visibly draft nor human-confirmed",
                ),
                _rule(
                    "earnings.pit_respected",
                    records,
                    lambda row: row["used_on"] >= row["disclosure_date"],
                    GateAction.BLOCK,
                    "earnings data used before its disclosure date",
                ),
                _rule(
                    "earnings.guidance_human_confirmed",
                    records,
                    lambda row: row["guidance_direction"] is None
                    or row["guidance_human_confirmed"],
                    GateAction.DEGRADE,
                    "guidance direction has not been human-confirmed",
                    failure_class=FailureClass.NOT_TESTED,
                ),
            ),
            on_failure=GateAction.BLOCK,
            requires_human=True,
            report_root=self.report_root,
        )


def _rule(
    name: str,
    records: Sequence[dict],
    predicate: Callable[[dict], bool],
    action: GateAction,
    failure_detail: str,
    *,
    failure_class: FailureClass = FailureClass.CHECK_ERROR,
) -> GateCheck:
    def evaluator(_: Sequence[dict]) -> CheckResult:
        matched = tuple(
            str(row.get("ticker", index))
            for index, row in enumerate(records)
            if not predicate(row)
        )
        passed = not matched
        return CheckResult(
            name=name,
            passed=passed,
            detail=(
                f"{name} passed for {len(records)} item(s)"
                if passed else f"{failure_detail}; matched={len(matched)}"
            ),
            matched_items=matched,
            failure_class=(
                FailureClass.DATA_AVAILABLE if passed else failure_class
            ),
            failure_action=None if passed else action,
        )

    return GateCheck(name=name, description=failure_detail, evaluator=evaluator, on_failure=action)
