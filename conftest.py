"""Fail early with an actionable message when core test dependencies are absent."""

from __future__ import annotations

from importlib.util import find_spec

import pytest


REQUIRED_TEST_DEPENDENCIES = {
    "duckdb": "duckdb>=1.3,<2.0",
    "pyarrow": "pyarrow>=18,<26",
}


def pytest_sessionstart(session: pytest.Session) -> None:
    missing = [
        requirement
        for module, requirement in REQUIRED_TEST_DEPENDENCIES.items()
        if find_spec(module) is None
    ]
    if missing:
        raise pytest.UsageError(
            "Missing required test dependencies: "
            + ", ".join(missing)
            + ". Install them with: python -m pip install -r requirements.txt"
        )
