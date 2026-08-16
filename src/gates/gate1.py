"""GATE-1 fact validation and front-end-ready coverage health report."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import yaml

from src.core.failure import FailureClass
from src.core.value import Tier, Value
from src.gates.base import (
    CheckResult,
    ContractField,
    Gate,
    GateAction,
    GateCheck,
    GateContract,
    GateResult,
)


class FactGate:
    def __init__(
        self,
        config_path: Path | str = Path("config/gates.yaml"),
        report_root: Path | str = Path("docs/gates"),
    ) -> None:
        self.config = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
        self.report_root = Path(report_root)

    def run(
        self,
        items: Sequence[Mapping[str, Any]],
        *,
        coverage: Mapping[str, tuple[int, int]],
        executed_at: datetime | None = None,
    ) -> GateResult:
        now = executed_at or datetime.now(timezone.utc)
        checks = self._checks(items, coverage, now.date())
        gate = Gate(
            gate_id="GATE-1",
            version="1.0",
            contract=GateContract((ContractField("symbol", (str,)), ContractField("facts", (dict,)))),
            checks=tuple(checks),
            on_failure=GateAction.DEGRADE,
            requires_human=False,
            report_root=self.report_root,
        )
        result = gate.run(items, executed_at=now)
        self._write_coverage(result.report_id, coverage)
        return result

    def _checks(
        self,
        items: Sequence[Mapping[str, Any]],
        coverage: Mapping[str, tuple[int, int]],
        now: date,
    ) -> list[GateCheck]:
        typed_bad: list[str] = []
        currency_bad: list[str] = []
        magnitude_bad: list[str] = []
        price_move_bad: list[str] = []
        stale: list[str] = []
        pit_bad: list[str] = []
        tier_bad: list[str] = []
        stale_substitution: list[str] = []
        expected_currency = {"CN": "CNY", "HK": "HKD", "US": "USD"}
        for item in items:
            symbol = str(item.get("symbol"))
            facts = item.get("facts", {})
            if not isinstance(facts, Mapping):
                typed_bad.append(symbol)
                continue
            for field, value in facts.items():
                if value is not None and not isinstance(value, Value):
                    typed_bad.append(f"{symbol}:{field}")
                    continue
                if value is None:
                    continue
                expected = expected_currency.get(str(item.get("market")))
                if value.currency and expected and value.currency != expected:
                    currency_bad.append(f"{symbol}:{field}:{value.currency}")
                if not _magnitude_sane(field, value.value):
                    magnitude_bad.append(f"{symbol}:{field}")
                if field in {"daily_return", "price_change_pct"} and value.value is not None:
                    if abs(value.value) > 0.30 and not item.get("corporate_action_on_as_of", False):
                        price_move_bad.append(f"{symbol}:{value.value:.2%}")
                if value.method.startswith("financial.") and (now - value.as_of).days > 180:
                    stale.append(f"{symbol}:{field}")
                best = item.get("configured_best_tier", {}).get(field)
                if best and _tier_rank(value.tier) > _tier_rank(Tier(best)):
                    tier_bad.append(f"{symbol}:{field}:{value.tier}>{best}")
            used_on = item.get("used_on")
            disclosure_date = item.get("disclosure_date")
            if isinstance(used_on, date) and isinstance(disclosure_date, date) and used_on < disclosure_date:
                pit_bad.append(symbol)
            if item.get("stale_substitution", False):
                stale_substitution.append(symbol)
        thresholds = self.config["gates"]["GATE-1"]["coverage_thresholds"]
        coverage_bad = []
        for field, threshold in thresholds.items():
            numerator, denominator = coverage.get(field, (0, 0))
            ratio = numerator / denominator if denominator else 0.0
            if ratio < float(threshold):
                coverage_bad.append(f"{field}:{numerator}/{denominator}<{float(threshold):.0%}")

        return [
            _check("fact.value_typed", typed_bad, FailureClass.CHECK_ERROR, GateAction.BLOCK),
            _check("fact.currency_consistent", currency_bad, FailureClass.SYMBOL_INVALID, GateAction.DEGRADE),
            _check("fact.magnitude_sane", magnitude_bad, FailureClass.DATA_UNAVAILABLE, GateAction.DEGRADE),
            _check("fact.price_move_sane", price_move_bad, FailureClass.DATA_UNAVAILABLE, GateAction.FLAG),
            _check("fact.freshness", stale, FailureClass.DATA_UNAVAILABLE, GateAction.FLAG),
            _check("fact.pit_respected", pit_bad, FailureClass.CHECK_ERROR, GateAction.BLOCK),
            _check("fact.tier_not_downgraded", tier_bad, FailureClass.DATA_UNAVAILABLE, GateAction.FLAG),
            _check("fact.coverage_threshold", coverage_bad, FailureClass.DATA_UNAVAILABLE, GateAction.DEGRADE),
            _check("fact.no_stale_substitution", stale_substitution, FailureClass.CHECK_ERROR, GateAction.BLOCK),
        ]

    def _write_coverage(
        self, report_id: str, coverage: Mapping[str, tuple[int, int]]
    ) -> None:
        directory = self.report_root / "GATE-1"
        directory.mkdir(parents=True, exist_ok=True)
        payload = {
            key: {
                "covered": values[0], "denominator": values[1],
                "ratio": values[0] / values[1] if values[1] else None,
            }
            for key, values in coverage.items()
        }
        json_path = directory / f"{report_id}.coverage.json"
        md_path = directory / f"{report_id}.coverage.md"
        if json_path.exists() or md_path.exists():
            raise FileExistsError(f"append-only coverage report exists: {report_id}")
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        labels = {
            "current_price": "现价", "daily_bars": "日线",
            "financial_statements": "三表", "valuation": "自建估值",
            "cn_disclosure_dates": "财报日历 A股",
            "hk_disclosure_dates": "财报日历 港股",
            "us_disclosure_dates": "财报日历 美股",
        }
        parts = [
            f"{labels.get(key, key)} {value['covered']}/{value['denominator']}"
            for key, value in payload.items()
        ]
        md_path.write_text(
            "# GATE-1 覆盖率体检\n\n" + " · ".join(parts) + "\n",
            encoding="utf-8",
        )


def _check(
    name: str,
    bad: Sequence[str],
    failure: FailureClass,
    action: GateAction,
) -> GateCheck:
    description = f"{name} violations={len(bad)}"
    return GateCheck(
        name=name,
        description=description,
        evaluator=lambda _, n=name, b=tuple(bad), d=description, f=failure, a=action: CheckResult(
            name=n,
            passed=not b,
            detail=d,
            matched_items=b,
            failure_class=FailureClass.DATA_AVAILABLE if not b else f,
            failure_action=None if not b else a,
        ),
        on_failure=action,
    )


def _magnitude_sane(field: str, value: float | None) -> bool:
    if value is None:
        return True
    field_lower = field.lower()
    if "price" in field_lower or "close" in field_lower:
        return 0 < value < 10_000_000
    if "share" in field_lower:
        return 0 < value < 100_000_000_000_000
    if "market_cap" in field_lower:
        return 0 < value < 10_000_000_000_000_000
    return abs(value) < 100_000_000_000_000_000


def _tier_rank(tier: Tier) -> int:
    return {Tier.T1: 1, Tier.T2: 2, Tier.T3: 3, Tier.T4: 4}[tier]
