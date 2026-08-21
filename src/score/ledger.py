"""Auditable L3 factor ledger with JSON and Markdown renderers."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from src.core.value import Value


@dataclass(frozen=True, slots=True)
class FactorLedgerRow:
    category: str
    factor_id: str
    scoring_method: str
    raw_value: Value
    percentile_type: str | None
    ranking_pool: str | None
    sample_size: int | None
    percentile: Value
    factor_score: Value
    factor_weight: float
    effective_category_weight: float
    contribution: Value
    status: str
    note: str

    @property
    def drill_down_intact(self) -> bool:
        return all(
            isinstance(item, Value)
            for item in (self.raw_value, self.percentile, self.factor_score, self.contribution)
        )

    def to_record(self) -> dict[str, Any]:
        payload = asdict(self)
        for field in ("raw_value", "percentile", "factor_score", "contribution"):
            payload[field] = getattr(self, field).to_record()
        return payload


@dataclass(frozen=True, slots=True)
class ScoreLedger:
    symbol: str
    market: str
    template_id: str | None
    rows: tuple[FactorLedgerRow, ...]
    raw_score: Value
    risk_deduction: Value
    final_score: Value
    display_score: int | None
    rating: str
    rating_color: str
    non_advisory: bool
    core_completeness: float
    p1_triggers: tuple[str, ...]
    redistribution_notes: tuple[str, ...]
    scoring_eligible: bool = True

    @property
    def contribution_total(self) -> float:
        return sum(row.contribution.value or 0.0 for row in self.rows)

    @property
    def ledger_balances(self) -> bool:
        if self.raw_score.value is None:
            return all(row.contribution.value is None for row in self.rows)
        return abs(self.contribution_total - self.raw_score.value) < 0.01

    def to_record(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "market": self.market,
            "template_id": self.template_id,
            "rows": [row.to_record() for row in self.rows],
            "raw_score": self.raw_score.to_record(),
            "risk_deduction": self.risk_deduction.to_record(),
            "final_score": self.final_score.to_record(),
            "display_score": self.display_score,
            "rating": self.rating,
            "rating_color": self.rating_color,
            "non_advisory": self.non_advisory,
            "core_completeness": self.core_completeness,
            "p1_triggers": list(self.p1_triggers),
            "redistribution_notes": list(self.redistribution_notes),
            "scoring_eligible": self.scoring_eligible,
        }

    def write(self, root: Path | str) -> tuple[Path, Path]:
        output = Path(root)
        output.mkdir(parents=True, exist_ok=True)
        json_path = output / f"{self.symbol}.json"
        md_path = output / f"{self.symbol}.md"
        json_path.write_text(
            json.dumps(self.to_record(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        md_path.write_text(self.to_markdown(), encoding="utf-8")
        return json_path, md_path

    def to_markdown(self) -> str:
        lines = [
            f"# {self.symbol} factor ledger",
            "",
            f"- Template: `{self.template_id or 'REFERENCE_ONLY'}`",
            f"- Score: `{self.display_score if self.display_score is not None else 'null'}`",
            f"- Research rating: `{self.rating}` (non-advisory)",
            f"- Core completeness: `{self.core_completeness:.1%}`",
            "",
            "| Category | Factor | 打分方式 | Raw | Source | Tier | Percentile type | Pool (N) | Percentile | Score | Weight | Contribution | Status |",
            "|---|---|---|---:|---|---|---|---|---:|---:|---:|---:|---|",
        ]
        for row in self.rows:
            pool = f"{row.ranking_pool} ({row.sample_size})" if row.ranking_pool else "-"
            lines.append(
                f"| {row.category} | `{row.factor_id}` | {row.scoring_method} | {row.raw_value.value} | "
                f"{row.raw_value.source} | {row.raw_value.tier.value} | "
                f"{row.percentile_type or '-'} | {pool} | {row.percentile.value} | "
                f"{row.factor_score.value} | {row.factor_weight:.4f} | "
                f"{row.contribution.value} | {row.status} |"
            )
        lines.extend(("", f"Contribution total: `{self.contribution_total:.6f}`", ""))
        return "\n".join(lines)
