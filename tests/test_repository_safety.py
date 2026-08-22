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


def test_guard_allows_only_named_synthetic_excel_fixtures():
    assert inspect("tests/fixtures/SHEN.xlsx", Path("tests/fixtures/SHEN.xlsx").read_bytes()) == []
    assert inspect("tests/fixtures/WU.xlsx", Path("tests/fixtures/WU.xlsx").read_bytes()) == []
    assert inspect("tests/fixtures/AUG.xlsx", Path("tests/fixtures/AUG.xlsx").read_bytes()) == []
    assert inspect("tests/fixtures/ZESONG.xlsx", Path("tests/fixtures/ZESONG.xlsx").read_bytes()) == []
    assert inspect("tests/fixtures/private.xlsx", "")
    assert "synthetic fixture checksum mismatch" in inspect(
        "tests/fixtures/SHEN.xlsx", b"not the approved synthetic workbook"
    )


def test_gitignore_keeps_private_excel_blocked_but_allows_named_fixtures():
    content = Path(".gitignore").read_text(encoding="utf-8")

    assert "*.xlsx" in content
    assert "!tests/fixtures/SHEN.xlsx" in content
    assert "!tests/fixtures/WU.xlsx" in content
    assert "!tests/fixtures/AUG.xlsx" in content
    assert "!tests/fixtures/ZESONG.xlsx" in content


def test_env_example_with_empty_placeholders_is_allowed():
    content = Path(".env.example").read_text(encoding="utf-8")
    assert inspect(".env.example", content) == []


def test_gate_six_reports_are_trackable_and_invalid_ignore_pattern_is_gone():
    content = Path(".gitignore").read_text(encoding="utf-8")
    assert "docs/gates/GATE-[0-5]/" in content
    assert "docs/gates/GATE-*/" not in content
    assert "/{backend*/" not in content


def test_confirmed_gate_six_report_points_to_additive_record():
    report_id = "GATE-6-20260816T025620.664910Z-c3415d96369f"
    report = Path("docs/gates/GATE-6") / f"{report_id}.md"
    confirmation = Path("docs/gates/GATE-6/confirmations") / f"{report_id}.json"

    assert confirmation.is_file()
    assert f"confirmations/{report_id}.json" in report.read_text(encoding="utf-8")
