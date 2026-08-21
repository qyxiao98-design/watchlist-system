"""GATE-2 methodology checks for versioned and traceable L2 calculations."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

import yaml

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


class MethodologyGate:
    def __init__(self, report_root: Path | str = Path("docs/gates")) -> None:
        self.report_root = Path(report_root)

    def run(
        self,
        methods: Sequence[Mapping[str, Any]],
        *,
        factor_config_path: Path | str = Path("config/factors/_base.yaml"),
        executed_at: datetime | None = None,
    ) -> GateResult:
        factor_config = yaml.safe_load(
            Path(factor_config_path).read_text(encoding="utf-8")
        )
        gate = Gate(
            gate_id="GATE-2",
            version="1.0",
            contract=GateContract(
                (
                    ContractField("method_id", (str,)),
                    ContractField("input_fields", (list, tuple)),
                    ContractField("pit_required", (bool,)),
                )
            ),
            checks=tuple(self._checks(methods, factor_config)),
            on_failure=GateAction.BLOCK,
            requires_human=True,
            report_root=self.report_root,
        )
        return gate.run(methods, executed_at=executed_at)

    @staticmethod
    def _checks(
        methods: Sequence[Mapping[str, Any]], factor_config: Mapping[str, Any]
    ) -> list[GateCheck]:
        ids = [str(item.get("method_id", "")) for item in methods]
        incomplete_ids = [
            str(index) for index, method_id in enumerate(ids)
            if ".v" not in method_id or not method_id.rsplit(".v", 1)[-1].isdigit()
        ]
        duplicates = sorted({item for item in ids if ids.count(item) > 1})
        input_bad = [item for item, spec in zip(ids, methods) if not spec.get("input_fields")]
        pit_bad = [
            item for item, spec in zip(ids, methods)
            if spec.get("pit_required") is not True
        ]
        percentile_bad = [
            item for item, spec in zip(ids, methods)
            if ("percentile" in item or item == "score.factor_cross_section.v1")
            and spec.get("percentile_type") not in {"TIME_SERIES", "CROSS_SECTION"}
        ]
        pool_bad = [
            item for item, spec in zip(ids, methods)
            if spec.get("percentile_type") == "CROSS_SECTION"
            and spec.get("ranking_pool_required") is not True
        ]
        negative_bad = [
            item for item, spec in zip(ids, methods)
            if (
                "percentile" in item
                or item in {"valuation.industry_median_pe.v1", "score.factor_cross_section.v1"}
            )
            and not spec.get("negative_handling")
        ]
        factors = factor_config.get("factors", {})
        allowed_methods = {"time_series_percentile", "threshold_band"}
        scoring_method_bad = [
            factor_id for factor_id, spec in factors.items()
            if spec.get("scoring_method") not in allowed_methods
        ]
        time_series_bad = [
            factor_id for factor_id, spec in factors.items()
            if spec.get("scoring_method") == "time_series_percentile"
            and (
                float(spec.get("window_years", 0)) <= 0
                or int(spec.get("minimum_observations", 0)) < 250
            )
        ]
        threshold_bad: list[str] = []
        for factor_id, spec in factors.items():
            if spec.get("scoring_method") != "threshold_band":
                continue
            source = factors.get(spec.get("threshold_alias"), {}) if spec.get("threshold_alias") else spec
            groups = list(source.get("bands_by_market", {}).values()) or [source.get("bands", [])]
            if not groups or any(
                not bands or any("basis" not in band or "score" not in band for band in bands)
                for bands in groups
            ):
                threshold_bad.append(factor_id)
        reference_allowed = {
            "valuation.pe_percentile.v1", "valuation.pb_percentile.v1",
            "valuation.ps_percentile.v1", "quality.roe_ttm.v2",
        }
        reference_bad = [
            factor_id for factor_id, spec in factors.items()
            if spec.get("cross_sectional_reference") is True
            and factor_id not in reference_allowed
        ]
        return [
            _rule("spec.method_id_complete", incomplete_ids + duplicates, "method IDs are versioned and unique"),
            _rule("spec.input_traceable", input_bad, "every method declares its input fields"),
            _rule("spec.pit_in_derivation", pit_bad, "every method requires PIT inputs"),
            _rule("spec.percentile_type_declared", percentile_bad, "every percentile declares its type"),
            _rule("spec.ranking_pool_declared", pool_bad, "cross-sectional methods require a declared pool"),
            _rule("spec.negative_handling", negative_bad, "percentile and PE methods declare negative handling"),
            _rule("factor.scoring_method_declared", scoring_method_bad, "every factor declares a supported scoring method"),
            _rule("factor.time_series_minimum", time_series_bad, "time-series factors require a window and at least 250 observations"),
            _rule("factor.threshold_basis", threshold_bad, "every threshold interval declares score and basis"),
            _rule("factor.cross_section_reference_scope", reference_bad, "cross-sectional reference is limited to PE/PB/PS/ROE"),
        ]


def _rule(name: str, bad: Sequence[str], detail: str) -> GateCheck:
    failures = tuple(bad)
    return GateCheck(
        name=name,
        description=detail,
        evaluator=lambda _, n=name, b=failures, d=detail: CheckResult(
            name=n,
            passed=not b,
            detail=f"{d}; violations={len(b)}",
            matched_items=b,
            failure_class=FailureClass.DATA_AVAILABLE if not b else FailureClass.CHECK_ERROR,
            failure_action=None if not b else GateAction.BLOCK,
        ),
        on_failure=GateAction.BLOCK,
    )
