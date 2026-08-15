"""Write non-empty JSON and Markdown audit reports for every gate execution."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from src.gates.base import GateResult


@dataclass(frozen=True, slots=True)
class GateReportPaths:
    json_path: Path
    markdown_path: Path


class GateReportWriter:
    """Persist a GateResult under docs/gates/{gate_id}/{timestamp}."""

    def __init__(self, output_root: Path | str = Path("docs/gates")) -> None:
        self.output_root = Path(output_root)

    def write(self, result: GateResult, *, timestamp: datetime | None = None) -> GateReportPaths:
        if not isinstance(result, GateResult):
            raise TypeError("result must be a GateResult")
        stamp = timestamp or datetime.now(timezone.utc)
        if stamp.tzinfo is None:
            raise ValueError("report timestamp must be timezone-aware")
        filename = stamp.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        directory = self.output_root / result.gate_id
        directory.mkdir(parents=True, exist_ok=True)
        json_path = directory / f"{filename}.json"
        markdown_path = directory / f"{filename}.md"
        payload = result.to_dict()
        json_text = json.dumps(payload, ensure_ascii=False, indent=2)
        markdown_text = self._markdown(payload)
        if not json_text.strip() or not markdown_text.strip():
            raise RuntimeError("gate reports must never be empty")
        json_path.write_text(json_text + "\n", encoding="utf-8")
        markdown_path.write_text(markdown_text, encoding="utf-8")
        return GateReportPaths(json_path=json_path, markdown_path=markdown_path)

    @staticmethod
    def _markdown(payload: dict) -> str:
        summary = payload["input_summary"]
        lines = [
            f"# {payload['gate_id']} Gate Report",
            "",
            f"- Version: `{payload['gate_version']}`",
            f"- Executed: `{payload['executed_at']}`",
            f"- Input items: {summary['item_count']}",
            f"- Sources: {', '.join(summary['sources']) if summary['sources'] else 'none recorded'}",
            f"- Time range: {summary['time_range']['start']} to {summary['time_range']['end']}",
            f"- Action: `{payload['action_taken'] or 'PASS'}`",
            f"- May proceed: `{str(payload['may_proceed']).lower()}`",
            f"- Requires human: `{str(payload['requires_human']).lower()}`",
            f"- Awaiting human: `{str(payload['awaiting_human']).lower()}`",
            "",
            "## Checks",
            "",
            "| Rule | Result | Failure class | Matched items | Detail |",
            "|---|---|---|---|---|",
        ]
        for check in payload["checks"]:
            matched = ", ".join(check["matched_items"]) or "-"
            detail = check["detail"].replace("|", "\\|")
            lines.append(
                f"| {check['name']} | {'PASS' if check['passed'] else 'FAIL'} | "
                f"{check['failure_class']} | {matched} | {detail} |"
            )
        lines.extend(["", "## Failure Classification", ""])
        for name, count in payload["failure_counts"].items():
            lines.append(f"- `{name}`: {count}")
        lines.extend([
            "",
            "## Human Confirmation",
            "",
            f"Confirmed by: {payload['confirmed_by'] or 'pending / not required'}",
            "",
        ])
        return "\n".join(lines)
