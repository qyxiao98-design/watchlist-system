"""Append-only JSON and Markdown audit records for gate runs and confirmations."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.gates.base import GateResult


@dataclass(frozen=True, slots=True)
class GateReportPaths:
    json_path: Path
    markdown_path: Path


class GateReportWriter:
    """Persist immutable gate reports under docs/gates/{gate_id}."""

    def __init__(self, output_root: Path | str = Path("docs/gates")) -> None:
        self.output_root = Path(output_root)

    def report_paths(self, gate_id: str, report_id: str) -> GateReportPaths:
        self._validate_identity(gate_id, report_id)
        directory = self.output_root / gate_id
        return GateReportPaths(
            json_path=directory / f"{report_id}.json",
            markdown_path=directory / f"{report_id}.md",
        )

    def confirmation_paths(self, gate_id: str, report_id: str) -> GateReportPaths:
        self._validate_identity(gate_id, report_id)
        directory = self.output_root / gate_id / "confirmations"
        return GateReportPaths(
            json_path=directory / f"{report_id}.json",
            markdown_path=directory / f"{report_id}.md",
        )

    def write(self, result: GateResult) -> GateReportPaths:
        if not isinstance(result, GateResult):
            raise TypeError("result must be a GateResult")
        paths = self.report_paths(result.gate_id, result.report_id)
        payload = result.to_dict()
        self._write_pair(paths, payload, self._markdown(payload))
        return paths

    def load(self, gate_id: str, report_id: str) -> GateResult:
        paths = self.report_paths(gate_id, report_id)
        if not paths.json_path.is_file() or not paths.markdown_path.is_file():
            raise FileNotFoundError(f"persisted gate report not found: {report_id}")
        payload = json.loads(paths.json_path.read_text(encoding="utf-8"))
        result = GateResult.from_dict(payload)
        if result.gate_id != gate_id or result.report_id != report_id:
            raise ValueError("persisted gate report identity mismatch")
        return result

    def confirmation_exists(self, gate_id: str, report_id: str) -> bool:
        paths = self.confirmation_paths(gate_id, report_id)
        return paths.json_path.exists() or paths.markdown_path.exists()

    def write_confirmation(
        self,
        original: GateResult,
        confirmed: GateResult,
    ) -> GateReportPaths:
        if original.report_id != confirmed.report_id or original.gate_id != confirmed.gate_id:
            raise ValueError("confirmation must reference the original report")
        if confirmed.confirmed_by is None or confirmed.confirmed_at is None:
            raise ValueError("confirmed result must include reviewer and timestamp")

        original_paths = self.report_paths(original.gate_id, original.report_id)
        payload = {
            "record_type": "gate_confirmation",
            "report_id": original.report_id,
            "gate_id": original.gate_id,
            "confirmed_by": confirmed.confirmed_by,
            "confirmed_at": confirmed.confirmed_at.isoformat(),
            "original_json_sha256": self._sha256(original_paths.json_path),
            "original_markdown_sha256": self._sha256(original_paths.markdown_path),
            "confirmed_result": confirmed.to_dict(),
        }
        paths = self.confirmation_paths(original.gate_id, original.report_id)
        self._write_pair(paths, payload, self._confirmation_markdown(payload))
        return paths

    @staticmethod
    def _write_pair(paths: GateReportPaths, payload: dict[str, Any], markdown: str) -> None:
        paths.json_path.parent.mkdir(parents=True, exist_ok=True)
        if paths.json_path.exists() or paths.markdown_path.exists():
            raise FileExistsError(f"append-only audit record already exists: {paths.json_path.stem}")
        json_text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        if not json_text.strip() or not markdown.strip():
            raise RuntimeError("gate audit records must never be empty")
        with paths.json_path.open("x", encoding="utf-8") as handle:
            handle.write(json_text)
        try:
            with paths.markdown_path.open("x", encoding="utf-8") as handle:
                handle.write(markdown)
        except Exception:
            paths.json_path.unlink(missing_ok=True)
            raise

    @staticmethod
    def _sha256(path: Path) -> str:
        if not path.is_file():
            raise FileNotFoundError(path)
        return hashlib.sha256(path.read_bytes()).hexdigest()

    @staticmethod
    def _validate_identity(gate_id: str, report_id: str) -> None:
        for name, value in (("gate_id", gate_id), ("report_id", report_id)):
            if not value.strip() or Path(value).name != value:
                raise ValueError(f"{name} must be a single safe path segment")

    @staticmethod
    def _markdown(payload: dict[str, Any]) -> str:
        summary = payload["input_summary"]
        if payload["confirmed_by"]:
            confirmation_name = payload["confirmed_by"]
            confirmation_time = payload["confirmed_at"]
        elif payload["requires_human"]:
            confirmation_name = "pending"
            confirmation_time = "pending"
        else:
            confirmation_name = "not required"
            confirmation_time = "not required"
        lines = [
            f"# {payload['gate_id']} Gate Report",
            "",
            f"- Report ID: `{payload['report_id']}`",
            f"- Version: `{payload['gate_version']}`",
            f"- Executed: `{payload['executed_at']}`",
            f"- Input items: {summary['item_count']}",
            f"- Sources: {', '.join(summary['sources']) if summary['sources'] else 'none recorded'}",
            f"- Time range: {summary['time_range']['start']} to {summary['time_range']['end']}",
            f"- Action: `{payload['action_taken'] or 'PASS'}`",
            f"- May proceed: `{str(payload['may_proceed']).lower()}`",
            f"- Requires human: `{str(payload['requires_human']).lower()}`",
            f"- Awaiting human: `{str(payload['awaiting_human']).lower()}`",
            f"- Passed checks: {payload['passed_checks']} / {payload['total_checks']}",
            "",
            "## Checks",
            "",
            "| Rule | Result | Failure class | Failure action | Matched items | Detail |",
            "|---|---|---|---|---|---|",
        ]
        for check in payload["checks"]:
            matched = ", ".join(check["matched_items"]) or "-"
            detail = check["detail"].replace("|", "\\|")
            lines.append(
                f"| {check['name']} | {'PASS' if check['passed'] else 'FAIL'} | "
                f"{check['failure_class']} | {check.get('failure_action') or '-'} | {matched} | {detail} |"
            )
        lines.extend(["", "## Failure Classification", ""])
        for name, count in payload["failure_counts"].items():
            lines.append(f"- `{name}`: {count}")
        lines.extend([
            "",
            "## Human Confirmation",
            "",
            f"Confirmed by: {confirmation_name}",
            f"Confirmed at: {confirmation_time}",
            "",
        ])
        return "\n".join(lines)

    @staticmethod
    def _confirmation_markdown(payload: dict[str, Any]) -> str:
        result = payload["confirmed_result"]
        return "\n".join([
            f"# {payload['gate_id']} Gate Confirmation",
            "",
            f"- Report ID: `{payload['report_id']}`",
            f"- Confirmed by: {payload['confirmed_by']}",
            f"- Confirmed at: `{payload['confirmed_at']}`",
            f"- Original JSON SHA-256: `{payload['original_json_sha256']}`",
            f"- Original Markdown SHA-256: `{payload['original_markdown_sha256']}`",
            f"- May proceed after confirmation: `{str(result['may_proceed']).lower()}`",
            f"- Action after confirmation: `{result['action_taken'] or 'PASS'}`",
            "",
            "This additive record does not modify the original gate report.",
            "",
        ])
