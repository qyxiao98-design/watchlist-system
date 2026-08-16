"""Four-stage scoring-template router with immutable priority order."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import yaml

from src.core.value import Value


@dataclass(frozen=True, slots=True)
class RoutingFacts:
    symbol: str
    market: str
    asset_type: str
    quarterly_net_income: tuple[Value, ...] = ()
    is_biotech: bool = False
    industry_code: str | None = None


@dataclass(frozen=True, slots=True)
class RoutingResult:
    symbol: str
    template_id: str | None
    industry: str | None
    stage: str
    reason: str
    manual_override_applied: bool
    scoring_eligible: bool

    @property
    def routed(self) -> bool:
        return self.template_id is not None or not self.scoring_eligible


class TemplateRouter:
    def __init__(
        self,
        config_path: Path | str = Path("config/template_routing.yaml"),
    ) -> None:
        self.config = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))

    def route(self, facts: RoutingFacts) -> RoutingResult:
        if facts.asset_type != "STOCK":
            return RoutingResult(
                facts.symbol,
                None,
                None,
                "REFERENCE_ONLY",
                f"{facts.asset_type} is an input/reference asset and is not stock-scored",
                False,
                False,
            )
        if _four_consecutive_losses(facts.quarterly_net_income):
            template = "T2A" if facts.is_biotech else "T9"
            return RoutingResult(
                facts.symbol,
                template,
                "biotech_pharma" if facts.is_biotech else "preprofit_frontier_tech",
                "STEP_1_PREPROFIT",
                "four consecutive reported quarters have negative parent net income",
                False,
                True,
            )
        if facts.symbol in set(self.config.get("digital_assets", ())):
            return RoutingResult(
                facts.symbol,
                "T8",
                "digital_assets",
                "STEP_2_DIGITAL_ASSET",
                "symbol is in the versioned digital-asset configuration",
                False,
                True,
            )
        industry_map = self.config.get("industry_to_template", {})
        template = industry_map.get(facts.industry_code) if facts.industry_code else None
        industry = facts.industry_code
        stage = "STEP_3_INDUSTRY" if template else "UNCLASSIFIED"
        reason = "industry classification mapping" if template else "no verified industry mapping"
        override = self.config.get("manual_overrides", {}).get(facts.symbol)
        if override:
            template = str(override["template"])
            industry = str(override["industry"])
            stage = "STEP_4_MANUAL_OVERRIDE"
            reason = str(override["reason"])
        return RoutingResult(
            facts.symbol,
            str(template) if template else None,
            industry,
            stage,
            reason,
            bool(override),
            True,
        )


def _four_consecutive_losses(values: Iterable[Value]) -> bool:
    facts = tuple(values)
    if len(facts) < 4:
        return False
    latest = facts[-4:]
    return all(item.value is not None and item.value < 0 for item in latest)
