"""Phase 3 tests for detect_anomalies, query_dataset, generate_quality_report, and LRU cache."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from raise_mcp.config import McpServerConfig
from raise_mcp.dataset_manager import DatasetManager
from raise_mcp.server import create_mcp_server

REPO_ROOT = Path(__file__).resolve().parents[2]
BENCHMARKS_DIR = REPO_ROOT / "benchmarks"
AI_AGENT_DIR = REPO_ROOT / "ai-agent"
MCP_SRC_DIR = REPO_ROOT / "dataveric-mcp" / "src"


def _make_server(allowed_dirs: tuple[Path, ...], max_file_mb: float = 50.0):
    config = McpServerConfig(
        allowed_dirs=allowed_dirs,
        max_file_mb=max_file_mb,
        redact_pii=True,
    )
    return create_mcp_server(config)


def _call_json(server, tool_name: str, arguments: dict) -> dict:
    """Invoke a registered MCP tool directly and return its structured JSON dict."""
    result = asyncio.run(server.call_tool(tool_name, arguments))
    assert result.is_error is False, f"Unexpected tool error: {result}"
    if result.structured_content is not None:
        return result.structured_content
    return json.loads(result.content[0].text)


def test_detect_anomalies_iris_and_clean_control():
    server = _make_server((BENCHMARKS_DIR,))

    # Iris benchmark contains injected extreme value 43.0 in SepalWidthCm (row 6)
    # and PetalLengthCm (row 8).
    iris = _call_json(
        server,
        "detect_anomalies",
        {"file_path": str(BENCHMARKS_DIR / "01_iris_semantic.csv")},
    )
    assert iris["dataset"]["file_name"] == "01_iris_semantic.csv"
    assert iris["methods_used"] == ["iqr", "modified_zscore"]
    assert "SepalWidthCm" in iris["affected_columns"]
    assert "PetalLengthCm" in iris["affected_columns"]
    assert "Species" in iris["skipped_non_numeric_columns"]

    by_col = {item["column"]: item for item in iris["column_results"]}
    sepal_res = by_col["SepalWidthCm"]
    assert 6 in sepal_res["affected_row_indices"]
    assert 6 in sepal_res["methods"]["iqr"]["outliers_sample"][0].values()
    assert 6 in sepal_res["consensus_row_indices"]
    assert "IQR check" in sepal_res["methods"]["iqr"]["explanation"]
    assert "Modified Z-score check" in sepal_res["methods"]["modified_zscore"]["explanation"]

    petal_res = by_col["PetalLengthCm"]
    assert 8 in petal_res["affected_row_indices"]
    assert 8 in petal_res["consensus_row_indices"]

    # Clean control dataset must have zero anomaly detections.
    clean = _call_json(
        server,
        "detect_anomalies",
        {"file_path": str(BENCHMARKS_DIR / "04_clean_control.csv")},
    )
    assert clean["affected_columns_count"] == 0
    assert clean["total_outlier_detections"] == 0

    # Invalid method name returns a clean structured error dict.
    invalid = _call_json(
        server,
        "detect_anomalies",
        {
            "file_path": str(BENCHMARKS_DIR / "01_iris_semantic.csv"),
            "methods": ["unknown_method"],
        },
    )
    assert "error" in invalid


def test_query_dataset_pagination_filtering_cap_and_pii_masking(tmp_path: Path):
    server = _make_server((BENCHMARKS_DIR, tmp_path))

    # 1. Pagination and column selection on Iris.
    page1 = _call_json(
        server,
        "query_dataset",
        {
            "file_path": str(BENCHMARKS_DIR / "01_iris_semantic.csv"),
            "columns": ["Id", "Species"],
            "offset": 0,
            "limit": 5,
        },
    )
    assert page1["selected_columns"] == ["Id", "Species"]
    assert page1["returned_rows_count"] == 5
    assert page1["has_more"] is True
    assert page1["next_offset"] == 5
    assert [row["row_index"] for row in page1["rows"]] == [1, 2, 3, 4, 5]

    page2 = _call_json(
        server,
        "query_dataset",
        {
            "file_path": str(BENCHMARKS_DIR / "01_iris_semantic.csv"),
            "columns": ["Id", "Species"],
            "offset": page1["next_offset"],
            "limit": 5,
        },
    )
    assert [row["row_index"] for row in page2["rows"]] == [6, 7, 8, 9, 10]

    # 2. Filtering: non-numeric blood_pressure on clinical patients CSV (row 9).
    clinical_filtered = _call_json(
        server,
        "query_dataset",
        {
            "file_path": str(BENCHMARKS_DIR / "02_clinical_patients.csv"),
            "filter_column": "blood_pressure",
            "condition": "is_non_numeric",
        },
    )
    assert clinical_filtered["matching_rows_count"] == 1
    assert clinical_filtered["rows"][0]["row_index"] == 9
    assert clinical_filtered["rows"][0]["data"]["blood_pressure"] == "invalid"

    # 3. Numeric filter: SepalWidthCm > 40 on Iris (row 6).
    iris_filtered = _call_json(
        server,
        "query_dataset",
        {
            "file_path": str(BENCHMARKS_DIR / "01_iris_semantic.csv"),
            "filter_column": "SepalWidthCm",
            "condition": "greater_than",
            "value": "40",
        },
    )
    assert iris_filtered["matching_rows_count"] == 1
    assert iris_filtered["rows"][0]["row_index"] == 6

    # 4. Hard cap: requesting 500 rows on a 120-row CSV returns at most 50 rows.
    large_csv = tmp_path / "large_120.csv"
    lines = ["id,value"] + [f"{i},{i * 10}" for i in range(1, 121)]
    large_csv.write_text("\n".join(lines) + "\n", encoding="utf-8")
    capped = _call_json(
        server,
        "query_dataset",
        {"file_path": str(large_csv), "offset": 0, "limit": 500},
    )
    assert capped["total_rows"] == 120
    assert capped["returned_rows_count"] == 50
    assert capped["limit"] == 50
    assert capped["has_more"] is True
    assert capped["next_offset"] == 50

    # 5. PII masking on HR dataset rows.
    hr_rows = _call_json(
        server,
        "query_dataset",
        {"file_path": str(BENCHMARKS_DIR / "03_hr_privacy_dups.csv"), "limit": 5},
    )
    assert "email" in hr_rows["pii_redacted_columns"]
    assert "full_name" in hr_rows["pii_redacted_columns"]
    serialized = json.dumps(hr_rows)
    assert "maria.papadopoulou@example.com" not in serialized
    assert "Maria Papadopoulou" not in serialized


def test_generate_quality_report_across_all_benchmarks():
    server = _make_server((BENCHMARKS_DIR,))

    # 1. Iris: plausibility (outliers) and consistency (inconsistent capitalization).
    iris_report = _call_json(
        server,
        "generate_quality_report",
        {"file_path": str(BENCHMARKS_DIR / "01_iris_semantic.csv")},
    )
    assert iris_report["generation_mode"] == "deterministic_local"
    assert iris_report["summary"]["total_findings"] >= 2
    iris_dims = iris_report["summary"]["findings_by_dimension"]
    assert iris_dims["plausibility"] >= 1
    assert iris_dims["consistency"] >= 1
    assert len(iris_report["recommendations"]) >= 1
    assert iris_report["findings"][0]["id"] == "F1"

    # 2. Clinical patients: completeness, validity, and consistency.
    clinical_report = _call_json(
        server,
        "generate_quality_report",
        {"file_path": str(BENCHMARKS_DIR / "02_clinical_patients.csv")},
    )
    clin_dims = clinical_report["summary"]["findings_by_dimension"]
    assert clin_dims["completeness"] >= 1
    assert clin_dims["validity"] >= 1
    assert clin_dims["consistency"] >= 1
    # Mixed date formats should be reported once per column (not duplicated).
    mixed_date_findings = [
        f
        for f in clinical_report["findings"]
        if "mixed date" in f["issue"].lower() and f["column"] == "admission_date"
    ]
    assert len(mixed_date_findings) <= 1

    # 3. HR privacy & duplicates: privacy + uniqueness, with zero raw PII leaked.
    hr_report = _call_json(
        server,
        "generate_quality_report",
        {"file_path": str(BENCHMARKS_DIR / "03_hr_privacy_dups.csv")},
    )
    hr_dims = hr_report["summary"]["findings_by_dimension"]
    assert hr_report["summary"]["pii_detected"] is True
    assert hr_report["summary"]["pii_redacted"] is True
    assert hr_dims["privacy"] >= 1
    assert hr_dims["uniqueness"] >= 1
    serialized_hr = json.dumps(hr_report)
    assert "maria.papadopoulou@example.com" not in serialized_hr
    assert "sofia.ioannou@example.com" not in serialized_hr
    assert "Maria Papadopoulou" not in serialized_hr
    assert "Sofia Ioannou" not in serialized_hr

    # 4. Clean control dataset: zero findings.
    clean_report = _call_json(
        server,
        "generate_quality_report",
        {"file_path": str(BENCHMARKS_DIR / "04_clean_control.csv")},
    )
    assert clean_report["summary"]["total_findings"] == 0
    assert clean_report["findings"] == []


def test_dataset_manager_invalidates_lru_cache_on_file_update(tmp_path: Path):
    csv_path = tmp_path / "changing.csv"
    csv_path.write_text("id,val\n1,10\n2,20\n", encoding="utf-8")

    config = McpServerConfig(allowed_dirs=(tmp_path,), cache_max_items=2)
    manager = DatasetManager(config)

    _, df_first = manager.load(str(csv_path))
    assert len(df_first) == 2

    # Advance briefly so filesystem mtime_ns is guaranteed to differ on all platforms.
    time.sleep(0.02)
    csv_path.write_text("id,val\n1,10\n2,20\n3,30\n4,40\n", encoding="utf-8")

    _, df_updated = manager.load(str(csv_path))
    assert len(df_updated) == 4


def test_stdio_end_to_end_anomalies_and_report():
    async def _run_stdio():
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([str(AI_AGENT_DIR), str(MCP_SRC_DIR)])

        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "raise_mcp.cli", "--allowed-dir", str(BENCHMARKS_DIR)],
            env=env,
        )

        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                anom_res = await session.call_tool(
                    "detect_anomalies",
                    {"file_path": str(BENCHMARKS_DIR / "01_iris_semantic.csv")},
                )
                assert anom_res.is_error is False
                anom_data = (
                    anom_res.structured_content
                    if anom_res.structured_content is not None
                    else json.loads(anom_res.content[0].text)
                )
                assert "SepalWidthCm" in anom_data["affected_columns"]

                rep_res = await session.call_tool(
                    "generate_quality_report",
                    {"file_path": str(BENCHMARKS_DIR / "02_clinical_patients.csv")},
                )
                assert rep_res.is_error is False
                rep_data = (
                    rep_res.structured_content
                    if rep_res.structured_content is not None
                    else json.loads(rep_res.content[0].text)
                )
                assert rep_data["summary"]["total_findings"] >= 3
                assert rep_data["generation_mode"] == "deterministic_local"

    asyncio.run(_run_stdio())
