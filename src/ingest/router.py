"""Market/field routing with tier order, per-symbol fallback, and no stale fill."""

from __future__ import annotations

from pathlib import Path
from typing import Mapping, Sequence

import yaml

from src.core.failure import FailureClass
from src.core.value import Tier, Value
from src.ingest.adapters import Adapter, build_adapters


class Router:
    def __init__(
        self,
        adapters: Mapping[str, Adapter] | None = None,
        config_path: Path | str = Path("config/sources.yaml"),
    ) -> None:
        self.config_path = Path(config_path)
        self.config = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        self.adapters = dict(adapters) if adapters is not None else build_adapters(config_path)
        self.last_failures: dict[str, FailureClass] = {}
        self.last_sources: dict[str, str] = {}
        self.last_pending: set[str] = set()
        blocked = set(self.config.get("blocked_sources", {}))
        routed = {
            item["source"]
            for route in self.config["routes"].values()
            for item in [route["primary"], *route.get("fallback", [])]
        }
        overlap = blocked & routed
        if overlap:
            raise ValueError(f"blocked sources cannot appear in routes: {sorted(overlap)}")

    def fetch(
        self, market: str, field: str, symbols: Sequence[str], **kwargs
    ) -> dict[str, Value | None]:
        adapter_field = str(kwargs.pop("adapter_field", field))
        route_key = f"{market.lower()}_{field}"
        route = self.config["routes"].get(route_key)
        if route is None:
            raise KeyError(f"source route is not configured: {route_key}")
        configured = [route["primary"], *route.get("fallback", [])]
        if self.config["policies"].get("prefer_highest_tier", True):
            configured = sorted(configured, key=lambda item: _tier_rank(Tier(item["tier"])))
        unresolved = list(dict.fromkeys(symbols))
        results: dict[str, Value | None] = {symbol: None for symbol in unresolved}
        self.last_failures = {}
        self.last_sources = {}
        self.last_pending = set()
        previous_rank = 0
        for source_config in configured:
            source_id = source_config["source"]
            configured_tier = Tier(source_config["tier"])
            rank = _tier_rank(configured_tier)
            if rank < previous_rank:
                raise RuntimeError("router attempted a lower-authority source before a higher one")
            previous_rank = rank
            adapter = self.adapters.get(source_id)
            if adapter is None or not unresolved:
                continue
            batch = adapter.fetch(unresolved, adapter_field, **kwargs)
            next_unresolved: list[str] = []
            for symbol in unresolved:
                value = batch.get(symbol)
                if value is None:
                    next_unresolved.append(symbol)
                    self.last_failures[symbol] = adapter.failures.get(
                        symbol, FailureClass.DATA_UNAVAILABLE
                    )
                    continue
                if not isinstance(value, Value):
                    raise TypeError(f"adapter {source_id} returned non-Value for {symbol}")
                if _tier_rank(value.tier) > rank:
                    raise RuntimeError(
                        f"adapter {source_id} returned tier {value.tier} below configured {configured_tier}"
                    )
                results[symbol] = value
                self.last_sources[symbol] = source_id
                self.last_failures.pop(symbol, None)
            unresolved = next_unresolved
        self.last_pending = set(unresolved)
        for symbol in unresolved:
            results[symbol] = None
            self.last_failures.setdefault(symbol, FailureClass.DATA_UNAVAILABLE)
        return results


def _tier_rank(tier: Tier) -> int:
    return {Tier.T1: 1, Tier.T2: 2, Tier.T3: 3, Tier.T4: 4}[tier]
