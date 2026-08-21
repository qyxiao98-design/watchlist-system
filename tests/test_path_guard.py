"""Repository guard: unit tests must not silently depend on machine-local paths."""

from __future__ import annotations

import ast
import re
from pathlib import Path


EXTERNAL_PATTERNS = (
    re.compile(r"^/(?:Users|home)/"),
    re.compile(r"^[A-Za-z]:[\\/]"),
    re.compile(r"(?:^|/)phase0_zero_cost/"),
)


def _is_live(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        isinstance(decorator, ast.Attribute)
        and decorator.attr == "live"
        and isinstance(decorator.value, ast.Attribute)
        and decorator.value.attr == "mark"
        for decorator in node.decorator_list
    )


def unguarded_external_references(source: str) -> list[tuple[str, str]]:
    tree = ast.parse(source)
    failures: list[tuple[str, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.name.startswith("test_") or _is_live(node):
            continue
        for child in ast.walk(node):
            if not isinstance(child, ast.Constant) or not isinstance(child.value, str):
                continue
            if any(pattern.search(child.value) for pattern in EXTERNAL_PATTERNS):
                failures.append((node.name, child.value))
    return failures


def test_no_unit_test_references_machine_local_or_ignored_evidence_paths():
    failures = []
    for path in sorted(Path("tests").glob("test_*.py")):
        if path.name == Path(__file__).name:
            continue
        for test_name, reference in unguarded_external_references(
            path.read_text(encoding="utf-8")
        ):
            failures.append(f"{path}:{test_name}:{reference}")
    assert failures == [], "external test dependencies must be marked @pytest.mark.live: " + "; ".join(failures)


def test_path_guard_counterexample_fails_without_live_and_passes_with_live():
    unsafe = "def test_bad():\n    p = '/Users/example/private.xlsx'\n"
    guarded = "@pytest.mark.live\ndef test_ok():\n    p = '/Users/example/private.xlsx'\n"
    assert unguarded_external_references(unsafe) == [
        ("test_bad", "/Users/example/private.xlsx")
    ]
    assert unguarded_external_references(guarded) == []
