"""v0.2.0 feature tests: Excel (.xlsx), validate_schema, preview_cleaning, categorical typos."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import openpyxl

from raise_mcp.config import McpServerConfig
from raise_mcp.server import create_mcp_server

REPO_ROOT = Path(__file__).resolve().parents[2]
BENCHMARKS_DIR = REPO_ROOT / "benchmarks"


def _make_server(allowed_dirs: tuple[Path, ...]):
    return create_mcp_server(McpServerConfig(allowed_dirs=allowed_dirs, redact_pii=True))


def _call_json(server, tool_name: str, arguments: dict) -> dict:
    result = asyncio.run(server.call_tool(tool_name, arguments))
    assert result.is_error is False, f"Unexpected tool error: {result}"
    if result.structured_content is not None:
        return result.structured_content
    return json.loads(result.content[0].text)


def test_excel_xlsx_end_to_end_and_validation(tmp_path: Path):
    xlsx_path = tmp_path / "study.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["patient_id", "age", "email"])
    ws.append(["P1", 30, "alice@example.org"])
    ws.append(["P1", 30, "alice@example.org"])  # exact duplicate
    ws.append(["P2", None, "bob@example.org"])   # missing age
    ws.append(["P3", 35, "carol@example.org"])
    ws.append(["P4", 32, "dave@example.org"])
    ws.append(["P5", 33, "eve@example.org"])
    ws.append(["P6", 200, "frank@example.org"])  # extreme outlier
    wb.save(xlsx_path)

    raw_before = xlsx_path.read_bytes()
    mtime_before = xlsx_path.stat().st_mtime_ns

    server = _make_server((tmp_path,))
    path_str = str(xlsx_path)

    profile = _call_json(server, "profile_dataset", {"file_path": path_str})
    assert profile["dataset"]["row_count"] == 7
    assert profile["dataset"]["column_count"] == 3
    assert profile["dataset"]["missing_cells"] == 1
    assert profile["dataset"]["duplicate_rows"] == 1
    assert "email" in profile["pii_redacted_columns"]
    assert "alice@example.org" not in json.dumps(profile)

    report = _call_json(server, "generate_quality_report", {"file_path": path_str})
    dims = report["summary"]["findings_by_dimension"]
    assert dims["completeness"] >= 1
    assert dims["uniqueness"] >= 1
    assert dims["plausibility"] >= 1
    assert dims["privacy"] >= 1
    assert "alice@example.org" not in json.dumps(report)

    # Confirm Excel file was never modified.
    assert xlsx_path.read_bytes() == raw_before
    assert xlsx_path.stat().st_mtime_ns == mtime_before

    # Duplicate header in Excel must be rejected cleanly.
    dup_xlsx = tmp_path / "dup_headers.xlsx"
    wb_dup = openpyxl.Workbook()
    ws_dup = wb_dup.active
    ws_dup.append(["age", "age"])
    ws_dup.append([20, 30])
    wb_dup.save(dup_xlsx)

    dup_res = _call_json(server, "profile_dataset", {"file_path": str(dup_xlsx)})
    assert dup_res["error_type"] == "invalid_dataset"
    assert "duplicate" in dup_res["error"].lower()


def test_validate_schema_madmp_fair_and_gdpr_conflict(tmp_path: Path):
    allowed = tmp_path / "allowed"
    secret = tmp_path / "secret"
    allowed.mkdir()
    secret.mkdir()
    secret_json = secret / "private.json"
    secret_json.write_text('{"properties": {}}', encoding="utf-8")
    bad_ext = allowed / "schema.txt"
    bad_ext.write_text("not json", encoding="utf-8")

    server = _make_server((BENCHMARKS_DIR, allowed))
    hr_csv = str(BENCHMARKS_DIR / "03_hr_privacy_dups.csv")
    hr_madmp = str(BENCHMARKS_DIR / "03_hr_privacy_dups.madmp.json")

    res = _call_json(
        server,
        "validate_schema",
        {"file_path": hr_csv, "schema_path": hr_madmp},
    )
    assert res["schema_file"] == "03_hr_privacy_dups.madmp.json"
    assert res["summary"]["conformant"] is False
    assert res["summary"]["rule_violations_count"] >= 1
    assert res["summary"]["pii_detected"] is True
    assert res["summary"]["madmp_compliance_conflict"] is True
    assert res["privacy_compliance"]["madmp_conflict"]["issue"] == "madmp_personal_data_contradiction"
    # Raw PII must never appear anywhere in the validation response.
    serialized = json.dumps(res)
    assert "maria.papadopoulou@example.com" not in serialized
    assert "Maria Papadopoulou" not in serialized

    # Path traversal on schema_path must be denied.
    trav = _call_json(
        server,
        "validate_schema",
        {
            "file_path": hr_csv,
            "schema_path": str(allowed / ".." / "secret" / "private.json"),
        },
    )
    assert trav["error_type"] == "access_denied"

    # Non-JSON schema_path must be rejected.
    non_json = _call_json(
        server,
        "validate_schema",
        {"file_path": hr_csv, "schema_path": str(bad_ext)},
    )
    assert non_json["error_type"] == "invalid_dataset"


def test_preview_cleaning_non_destructive_and_pii_masking(tmp_path: Path):
    csv_path = tmp_path / "messy.csv"
    csv_path.write_text(
        "name,score\n  Alice  ,10\nBob,?\nCarol,20\nDave,\nEve,30\n",
        encoding="utf-8",
    )
    raw_before = csv_path.read_bytes()

    server = _make_server((tmp_path, BENCHMARKS_DIR))

    # 1. Trim whitespace preview.
    trim_res = _call_json(
        server,
        "preview_cleaning",
        {"file_path": str(csv_path), "column": "name", "operation": "trim_whitespace"},
    )
    assert trim_res["non_destructive_guarantee"] is True
    assert trim_res["rows_changed_count"] == 1
    assert trim_res["before_after_sample"][0]["before"] == "  Alice  "
    assert trim_res["before_after_sample"][0]["after"] == "Alice"

    # 2. Replace placeholder '?' with null.
    ph_res = _call_json(
        server,
        "preview_cleaning",
        {
            "file_path": str(csv_path),
            "column": "score",
            "operation": "replace_placeholders_with_null",
        },
    )
    assert ph_res["rows_changed_count"] >= 1
    assert any(item["before"] == "?" and item["after"] is None for item in ph_res["before_after_sample"])

    # 3. Fill missing numeric median.
    med_res = _call_json(
        server,
        "preview_cleaning",
        {"file_path": str(csv_path), "column": "score", "operation": "fill_missing_median"},
    )
    assert med_res["rows_changed_count"] >= 1

    # Original file on disk must remain byte-for-byte untouched.
    assert csv_path.read_bytes() == raw_before

    # 4. PII masking when previewing email column.
    pii_preview = _call_json(
        server,
        "preview_cleaning",
        {
            "file_path": str(BENCHMARKS_DIR / "03_hr_privacy_dups.csv"),
            "column": "email",
            "operation": "uppercase",
        },
    )
    assert pii_preview["pii_redacted"] is True
    assert "maria.papadopoulou@example.com" not in json.dumps(pii_preview)


def test_categorical_typo_detection_and_clean_control(tmp_path: Path):
    trial_csv = tmp_path / "trial_typos.csv"
    trial_csv.write_text(
        "\n".join([
            "patient_id,age,study_arm",
            "P1,45,Control",
            "P2,52,Treatment_A",
            "P3,39,Treatment_B",
            "P4,61,Control",
            "P5,48,Treatment_A",
            "P6,55,Treatment_B",
            "P7,42,Control",
            "P8,49,Treatment_A",
            "P9,51,Treatment_B",
            "P10,47,Control_X",
            "P11,53,Treatment_A",
            "P12,44,Treatment_B",
        ]) + "\n",
        encoding="utf-8",
    )

    server = _make_server((tmp_path, BENCHMARKS_DIR))

    anom = _call_json(server, "detect_anomalies", {"file_path": str(trial_csv)})
    assert "study_arm" in anom["categorical_affected_columns"]
    study_entry = next(c for c in anom["categorical_results"] if c["column"] == "study_arm")
    assert any(
        t["value"] == "Control_X" and t["similar_frequent_category"] == "Control"
        for t in study_entry["potential_typos"]
    )

    report = _call_json(server, "generate_quality_report", {"file_path": str(trial_csv)})
    assert any(
        f["column"] == "study_arm" and "typo" in f["issue"].lower()
        for f in report["findings"]
    )

    # Clean control dataset must remain completely free of false positives.
    clean_anom = _call_json(
        server,
        "detect_anomalies",
        {"file_path": str(BENCHMARKS_DIR / "04_clean_control.csv")},
    )
    assert clean_anom["categorical_affected_columns"] == []
    clean_report = _call_json(
        server,
        "generate_quality_report",
        {"file_path": str(BENCHMARKS_DIR / "04_clean_control.csv")},
    )
    assert clean_report["summary"]["total_findings"] == 0
