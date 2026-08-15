#!/usr/bin/env python3
"""Reject credentials and data files before they enter Git history."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path


FORBIDDEN_SUFFIXES = {
    ".db", ".duckdb", ".key", ".parquet", ".pem", ".sqlite3", ".xlsx",
}
FORBIDDEN_NAMES = {".env"}
SECRET_PATTERNS = {
    "OpenAI-style key": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b"),
    "GitHub token": re.compile(r"\bgh[opusr]_[A-Za-z0-9]{20,}\b"),
    "private-key block": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "assigned credential": re.compile(
        r"(?im)\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|secret|password)\b"
        r"\s*[:=]\s*['\"]?[A-Za-z0-9_./+=-]{16,}"
    ),
}


def scan_content(content: str) -> list[str]:
    return [label for label, pattern in SECRET_PATTERNS.items() if pattern.search(content)]


def staged_paths() -> list[str]:
    result = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
        check=True, capture_output=True,
    )
    return [item.decode("utf-8") for item in result.stdout.split(b"\0") if item]


def staged_content(path: str) -> str:
    result = subprocess.run(["git", "show", f":{path}"], check=True, capture_output=True)
    return result.stdout.decode("utf-8", errors="ignore")


def inspect(path: str, content: str) -> list[str]:
    reasons = []
    item = Path(path)
    if item.name in FORBIDDEN_NAMES and item.name != ".env.example":
        reasons.append("credential file")
    if item.suffix.lower() in FORBIDDEN_SUFFIXES:
        reasons.append(f"forbidden data/credential extension {item.suffix.lower()}")
    reasons.extend(scan_content(content))
    return reasons


def run_staged_scan() -> int:
    findings: list[tuple[str, list[str]]] = []
    for path in staged_paths():
        reasons = inspect(path, staged_content(path))
        if reasons:
            findings.append((path, reasons))
    if findings:
        print("Commit blocked by repository safety gate:", file=sys.stderr)
        for path, reasons in findings:
            print(f"- {path}: {', '.join(reasons)}", file=sys.stderr)
        return 1
    print("Repository safety gate passed.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true", help="scan the staged Git snapshot")
    args = parser.parse_args()
    if not args.staged:
        parser.error("--staged is required")
    return run_staged_scan()


if __name__ == "__main__":
    raise SystemExit(main())
