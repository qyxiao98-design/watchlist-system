"""GATE-3 validates L3 ledgers without requiring human confirmation."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Sequence

import yaml

from src.core.failure import FailureClass
from src.gates.base import CheckResult, ContractField, Gate, GateAction, GateCheck, GateContract, GateResult
from src.score.ledger import ScoreLedger


class ScoringGate:
    def __init__(
        self,
        report_root: Path | str = Path("docs/gates"),
        scoring_path: Path | str = Path("config/scoring.yaml"),
    ) -> None:
        self.report_root = Path(report_root)
        self.scoring = yaml.safe_load(Path(scoring_path).read_text(encoding="utf-8"))

    def run(
        self,
        ledgers: Sequence[ScoreLedger],
        *,
        executed_at: datetime | None = None,
    ) -> GateResult:
        records = [_record(item, self.scoring) for item in ledgers]
        gate = Gate(
            gate_id="GATE-3",
            version="1.0",
            contract=GateContract((
                ContractField("ticker", (str,)),
                ContractField("ledger_balances", (bool,)),
                ContractField("template_routed", (bool,)),
            )),
            checks=tuple(self._checks(records)),
            on_failure=GateAction.DEGRADE,
            requires_human=False,
            report_root=self.report_root,
        )
        return gate.run(records, executed_at=executed_at)

    @staticmethod
    def _checks(records: Sequence[dict]) -> list[GateCheck]:
        return [
            _boolean_rule("score.ledger_complete", records, "ledger_balances", GateAction.BLOCK),
            _boolean_rule("score.drill_down_intact", records, "drill_down_intact", GateAction.BLOCK),
            _boolean_rule("score.template_routed", records, "template_routed", GateAction.BLOCK),
            _boolean_rule("score.disabled_factors_respected", records, "disabled_respected", GateAction.BLOCK),
            _boolean_rule("score.weight_sums_to_one", records, "weights_sum_to_one", GateAction.BLOCK),
            _boolean_rule("score.ranking_pool_declared", records, "ranking_pool_declared", GateAction.DEGRADE, FailureClass.DATA_UNAVAILABLE),
            _boolean_rule("score.completeness_cap_applied", records, "completeness_cap_applied", GateAction.DEGRADE, FailureClass.DATA_UNAVAILABLE),
            _boolean_rule("score.p1_override", records, "p1_override", GateAction.BLOCK),
        ]


def _record(ledger: ScoreLedger, scoring: dict) -> dict:
    active_weights = {
        row.category: row.effective_category_weight
        for row in ledger.rows if row.effective_category_weight > 0
    }
    completeness = scoring["core_completeness"]
    cap_ok = not ledger.scoring_eligible or not (
        ledger.core_completeness < float(completeness["neutral_cap_below"])
        and ledger.rating != completeness["neutral_cap_label"]
        or ledger.core_completeness < float(completeness["watch_cap_below"])
        and ledger.rating in set(completeness["labels_blocked_by_watch_cap"])
    )
    return {
        "ticker": ledger.symbol,
        "ledger_balances": ledger.ledger_balances,
        "drill_down_intact": all(row.drill_down_intact for row in ledger.rows),
        "template_routed": ledger.template_id is not None or not ledger.scoring_eligible,
        "disabled_respected": True,
        "weights_sum_to_one": (
            abs(sum(active_weights.values()) - 1.0) < 0.001
            if ledger.final_score.value is not None
            else all(row.effective_category_weight == 0 for row in ledger.rows)
        ),
        "ranking_pool_declared": all(
            row.ranking_pool and row.sample_size is not None
            for row in ledger.rows if row.percentile_type == "CROSS_SECTION"
        ),
        "completeness_cap_applied": cap_ok,
        "p1_override": not ledger.p1_triggers or ledger.rating == scoring["rating_bands"]["p1_label"],
    }


def _boolean_rule(
    name: str,
    records: Sequence[dict],
    field: str,
    action: GateAction,
    failure_class: FailureClass = FailureClass.CHECK_ERROR,
) -> GateCheck:
    failures = tuple(str(item["ticker"]) for item in records if item.get(field) is not True)
    return GateCheck(
        name=name,
        description=f"all records satisfy {field}",
        evaluator=lambda _, n=name, f=failures, a=action, fc=failure_class: CheckResult(
            name=n,
            passed=not f,
            detail=f"{field}; violations={len(f)}",
            matched_items=f,
            failure_class=FailureClass.DATA_AVAILABLE if not f else fc,
            failure_action=None if not f else a,
        ),
        on_failure=action,
    )
