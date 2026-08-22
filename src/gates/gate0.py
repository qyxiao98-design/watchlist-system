"""GATE-0: immutable six-section universe preview and explicit apply step."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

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
from src.ingest.universe import UniverseBuildResult, UniverseBuilder, UniverseRecord, record_maps
from src.ingest.warehouse import Warehouse
from src.ingest.identity import IdentityResolver


class UniverseGate:
    """Run never mutates the universe; confirm is the only write path."""

    def __init__(
        self,
        *,
        builder: UniverseBuilder | None = None,
        warehouse: Warehouse | None = None,
        identity_resolver: IdentityResolver | None = None,
        report_root: Path | str = Path("docs/gates"),
    ) -> None:
        self.builder = builder or UniverseBuilder()
        self.warehouse = warehouse or Warehouse()
        self.identity_resolver = identity_resolver if identity_resolver is not None else (IdentityResolver() if builder is None else None)
        self.report_root = Path(report_root)

    def run(self, *, executed_at: datetime | None = None) -> GateResult:
        build = self.builder.build()
        if self.identity_resolver is not None:
            build = self.identity_resolver.enrich(build)
        previous = {row["symbol"]: row for row in self.warehouse.active_symbols()}
        self._append_identity_diagnostics(build, previous)
        proposed = {item.symbol: item for item in build.records}
        sections = self._sections(build, previous, proposed)
        checks = self._checks(build, sections)
        gate = Gate(
            gate_id="GATE-0",
            version="1.0",
            contract=GateContract((ContractField("symbol", (str,)),)),
            checks=tuple(checks),
            on_failure=GateAction.BLOCK,
            requires_human=True,
            report_root=self.report_root,
        )
        result = gate.run(record_maps(build.records), executed_at=executed_at)
        preview = {
            "report_id": result.report_id,
            "gate_result": result.to_dict(),
            "sections": sections,
            "proposed_records": [item.to_dict() for item in build.records],
            "configured_archives": build.archived_hits,
        }
        self._write_preview(result.report_id, preview)
        self._write_conflict_files(result.report_id, sections["D_new_conflicts"])
        return result

    def confirm(
        self,
        report_id: str,
        *,
        confirmed_by: str,
        confirmed_at: datetime,
    ) -> GateResult:
        preview = self._load_preview(report_id)
        gate = Gate(
            gate_id="GATE-0",
            version="1.0",
            contract=GateContract((ContractField("symbol", (str,)),)),
            checks=(GateCheck("placeholder", "not re-run on confirmation", lambda _: _pass("placeholder")),),
            on_failure=GateAction.BLOCK,
            requires_human=True,
            report_root=self.report_root,
        )
        confirmed = gate.confirm(
            report_id, confirmed_by=confirmed_by, confirmed_at=confirmed_at
        )
        if confirmed.may_proceed:
            records = [_record_from_dict(item) for item in preview["proposed_records"]]
            self.warehouse.apply_universe(
                records,
                report_id=report_id,
                confirmed_by=confirmed_by,
                confirmed_at=confirmed_at,
                configured_archives=preview.get("configured_archives", []),
            )
        return confirmed

    def _checks(
        self, build: UniverseBuildResult, sections: Mapping[str, Any]
    ) -> list[GateCheck]:
        def check(name: str, passed: bool, detail: str, failure: FailureClass, items=()):
            return GateCheck(
                name,
                detail,
                lambda _, n=name, p=passed, d=detail, f=failure, i=tuple(items): CheckResult(
                    n, p, d, i,
                    FailureClass.DATA_AVAILABLE if p else f,
                    None if p else GateAction.BLOCK,
                ),
                GateAction.BLOCK,
            )

        unreadable = [item["source_file"] for item in build.file_summaries if not item["readable"]]
        malformed_hk = [
            item.symbol for item in build.records
            if item.market == "HK" and not re_hk(item.symbol)
        ]
        missing_type = [item.symbol for item in build.records if not item.asset_type]
        missing_watcher = [item.symbol for item in build.records if not item.watchers]
        identity_missing = [
            item.symbol for item in build.records
            if item.asset_type in {"STOCK", "ETF"} and not item.entity_identifier
        ]
        return [
            check("universe.file_readable", not unreadable,
                  f"configured files readable and non-empty; failures={len(unreadable)}",
                  FailureClass.DATA_UNAVAILABLE, unreadable),
            check("universe.symbol_parsable", not build.invalid_rows,
                  f"unparsable rows={len(build.invalid_rows)}",
                  FailureClass.SYMBOL_INVALID,
                  [str(item.get("source_value")) for item in build.invalid_rows]),
            check("universe.hk_zero_padded", not malformed_hk,
                  f"non-four-digit HK symbols={len(malformed_hk)}",
                  FailureClass.SYMBOL_INVALID, malformed_hk),
            check("universe.no_unresolved_conflict", not build.conflicts,
                  f"unresolved code/name conflicts={len(build.conflicts)}",
                  FailureClass.SYMBOL_INVALID,
                  [item["symbol"] for item in build.conflicts]),
            check("universe.entity_identity_stable", not any(
                      item.get("conflict_type") == "ENTITY_IDENTITY_CHANGED" for item in build.conflicts
                  ),
                  f"missing identities={len(identity_missing)} (non-blocking, listed in preview); changed identities="
                  f"{sum(item.get('conflict_type') == 'ENTITY_IDENTITY_CHANGED' for item in build.conflicts)}",
                  FailureClass.SYMBOL_INVALID,
                  identity_missing + [item["symbol"] for item in build.conflicts if item.get("conflict_type") == "ENTITY_IDENTITY_CHANGED"]),
            check("universe.removal_reviewed", "C_removals" in sections,
                  "all proposed removals are rendered in section C",
                  FailureClass.NOT_TESTED),
            check("universe.asset_type_assigned", not missing_type,
                  f"missing asset types={len(missing_type)}",
                  FailureClass.DATA_UNAVAILABLE, missing_type),
            check("universe.watcher_assigned", not missing_watcher,
                  f"missing watchers={len(missing_watcher)}",
                  FailureClass.DATA_UNAVAILABLE, missing_watcher),
        ]

    @staticmethod
    def _sections(
        build: UniverseBuildResult,
        previous: Mapping[str, Mapping[str, Any]],
        proposed: Mapping[str, UniverseRecord],
    ) -> dict[str, Any]:
        added = [
            {
                "symbol": item.symbol,
                "watchers": item.watcher_label,
                "market": item.market,
                "asset_type": item.asset_type,
            }
            for symbol, item in proposed.items() if symbol not in previous
        ]
        removed = [
            {
                "symbol": symbol,
                "watchers": item["watchers"],
                "notice": "研究记录与决策记录将保留，但不再活跃展示",
            }
            for symbol, item in previous.items() if symbol not in proposed
        ]
        conflict_groups: dict[str, list[dict[str, Any]]] = {}
        for item in build.conflicts:
            conflict_groups.setdefault(str(item.get("watcher", "UNASSIGNED")), []).append(item)
        return {
            "A_summary": {
                "files": build.file_summaries,
                "source_rows": sum(item["row_count"] for item in build.file_summaries),
                "proposed_total": len(build.records),
                "asset_type_counts": build.asset_type_counts,
                "previous_total": len(previous),
                "added": len(added),
                "removed": len(removed),
                "current_baseline": (
                    f"{len(build.records)} total / "
                    f"{build.asset_type_counts.get('STOCK', 0)} stocks / "
                    f"{build.asset_type_counts.get('ETF', 0)} ETFs"
                ),
                "stage_zero_baseline": "145 total / 135 stocks",
            },
            "B_additions": added,
            "C_removals": removed,
            "D_new_conflicts": conflict_groups,
            "E_inferred_visual_confirmation": build.inferred_items,
            "F_automatic_actions": {
                "aliases": build.alias_hits,
                "duplicates": build.duplicates,
                "archived_resurfaced": build.archived_hits,
                "dual_listings": build.dual_listing_hits,
                "multi_listing_screen": build.dual_listing_candidates,
                "listing_history_warnings": build.identity_warnings,
                "missing_entity_identities": [
                    item.symbol for item in build.records
                    if item.asset_type in {"STOCK", "ETF"} and not item.entity_identifier
                ],
                "imported_price_snapshots": [
                    asdict(item) for item in build.imported_price_snapshots
                ],
                "non_tradable_watch": build.non_tradable_watch,
            },
        }

    def _append_identity_diagnostics(
        self,
        build: UniverseBuildResult,
        previous: Mapping[str, Mapping[str, Any]],
    ) -> None:
        archived: dict[str, Mapping[str, Any]] = {}
        with self.warehouse.connect() as connection:
            for row in connection.execute(
                "SELECT * FROM archived_symbols ORDER BY archive_id"
            ).fetchall():
                archived[row["symbol"]] = dict(row)
        for item in build.records:
            baseline = previous.get(item.symbol) or archived.get(item.symbol)
            if not baseline:
                continue
            old_identity = baseline.get("entity_identifier")
            if old_identity and item.entity_identifier and old_identity != item.entity_identifier:
                build.conflicts.append({
                    "symbol": item.symbol,
                    "watcher": item.watcher_label,
                    "excel_name": item.name,
                    "lookup_result": item.entity_identifier,
                    "previous_entity_identifier": old_identity,
                    "conflict_type": "ENTITY_IDENTITY_CHANGED",
                    "suggested_action": "疑似代码回收；须人工核实后才能继续。",
                })
            old_start = baseline.get("listing_start_date")
            if old_start and item.listing_start_date and item.listing_start_date > old_start:
                build.identity_warnings.append({
                    "symbol": item.symbol,
                    "previous_earliest_history_date": old_start,
                    "current_earliest_history_date": item.listing_start_date,
                    "warning": "疑似代码回收或重新上市",
                })

    def _preview_paths(self, report_id: str) -> tuple[Path, Path]:
        directory = self.report_root / "GATE-0"
        return directory / f"{report_id}.preview.json", directory / f"{report_id}.preview.md"

    def _write_preview(self, report_id: str, preview: dict[str, Any]) -> None:
        json_path, markdown_path = self._preview_paths(report_id)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        if json_path.exists() or markdown_path.exists():
            raise FileExistsError(f"append-only preview already exists: {report_id}")
        json_path.write_text(
            json.dumps(preview, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        sections = preview["sections"]
        lines = ["# GATE-0 名单预演", "", f"- Report ID: `{report_id}`", "- 状态: 等待人工确认", ""]
        titles = {
            "A_summary": "A. 汇总", "B_additions": "B. 新增",
            "C_removals": "C. 将移出", "D_new_conflicts": "D. 新冲突",
            "E_inferred_visual_confirmation": "E. 待目视确认的推断项",
            "F_automatic_actions": "F. 已自动处理",
        }
        for key, title in titles.items():
            lines.extend([f"## {title}", "", "```json", json.dumps(sections[key], ensure_ascii=False, indent=2), "```", ""])
        markdown_path.write_text("\n".join(lines), encoding="utf-8")

    def _load_preview(self, report_id: str) -> dict[str, Any]:
        json_path, _ = self._preview_paths(report_id)
        return json.loads(json_path.read_text(encoding="utf-8"))

    def _write_conflict_files(self, report_id: str, groups: Mapping[str, Any]) -> None:
        directory = self.report_root / "GATE-0" / "conflicts"
        directory.mkdir(parents=True, exist_ok=True)
        for watcher, conflicts in groups.items():
            target = directory / f"{report_id}-{watcher}.md"
            if target.exists():
                raise FileExistsError(f"append-only conflict report exists: {target}")
            lines = [f"# {watcher} 名单冲突", ""]
            for item in conflicts:
                lines.extend([
                    f"## {item['symbol']}",
                    f"- Excel 原值/名称: {item.get('symbol')} / {item.get('excel_name')}",
                    f"- 接口反查: {item.get('lookup_result')}",
                    f"- 建议处置: {item.get('suggested_action')}", "",
                ])
            target.write_text("\n".join(lines), encoding="utf-8")


def re_hk(symbol: str) -> bool:
    return len(symbol) == 7 and symbol[:4].isdigit() and symbol.endswith(".HK")


def _pass(name: str) -> CheckResult:
    return CheckResult(name, True, "not re-run during confirmation")


def _record_from_dict(item: Mapping[str, Any]) -> UniverseRecord:
    return UniverseRecord(
        symbol=str(item["symbol"]),
        source_values=tuple(item["source_values"]),
        name=str(item["name"]),
        market=str(item["market"]),
        asset_type=str(item["asset_type"]),
        watchers=tuple(item["watchers"]),
        source_files=tuple(item["source_files"]),
        yfinance_symbol=item.get("yfinance_symbol"),
        resolution_type=item.get("resolution_type"),
        entity_id=item.get("entity_id"),
        entity_identifier=item.get("entity_identifier"),
        listing_start_date=item.get("listing_start_date"),
        risk_flags=tuple(item.get("risk_flags", [])),
    )
