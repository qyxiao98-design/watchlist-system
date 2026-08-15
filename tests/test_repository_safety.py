from pathlib import Path

from scripts.pre_commit_guard import inspect, scan_content


def test_secret_scanner_detects_key_without_storing_one_in_repository():
    synthetic = "sk-" + "a" * 32
    assert "OpenAI-style key" in scan_content(f"OPENAI_API_KEY={synthetic}")


def test_secret_scanner_detects_assigned_generic_credential():
    synthetic = "x" * 24
    assert "assigned credential" in scan_content(f"api_key={synthetic}")


def test_guard_rejects_data_extensions():
    assert inspect("portfolios/private.xlsx", "")
    assert inspect("data/warehouse.parquet", "")
    assert inspect("data/business.sqlite3", "")


def test_env_example_with_empty_placeholders_is_allowed():
    content = Path(".env.example").read_text(encoding="utf-8")
    assert inspect(".env.example", content) == []
