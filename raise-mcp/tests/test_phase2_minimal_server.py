"""Phase 2 tests for the minimal standalone RAISE MCP Server (3 tools + security + STDIO)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from raise_mcp.config import McpServerConfig
from raise_mcp.server import create_mcp_server

REPO_ROOT = Path(__file__).resolve().parents[2]
BENCHMARKS_DIR = REPO_ROOT / "benchmarks"
AI_AGENT_DIR = REPO_ROOT / "ai-agent"
MCP_SRC_DIR = REPO_ROOT / "raise-mcp" / "src"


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


def test_tool_discovery_exposes_all_eight_tools():
    server = _make_server((BENCHMARKS_DIR,))
    tools = asyncio.run(server.list_tools())

    tool_names = {tool.name for tool in tools}
    assert tool_names == {
        "profile_dataset",
        "assess_data_quality",
        "detect_anomalies",
        "detect_pii",
        "query_dataset",
        "generate_quality_report",
        "validate_schema",
        "preview_cleaning",
    }

    for tool in tools:
        assert tool.description and tool.description.strip()
        assert isinstance(tool.input_schema, dict)
        assert "file_path" in tool.input_schema.get("properties", {})
        assert "file_path" in tool.input_schema.get("required", [])


def test_profile_dataset_iris_and_pii_masking_on_hr():
    server = _make_server((BENCHMARKS_DIR,))

    # 1. Profile a numeric/categorical research dataset (Iris)
    iris_result = _call_json(
        server,
        "profile_dataset",
        {"file_path": str(BENCHMARKS_DIR / "01_iris_semantic.csv")},
    )
    assert iris_result["dataset"]["file_name"] == "01_iris_semantic.csv"
    assert iris_result["dataset"]["row_count"] > 0
    assert iris_result["dataset"]["column_count"] > 0
    assert iris_result["pii_redacted_columns"] == []
    assert len(iris_result["columns"]) == iris_result["dataset"]["column_count"]

    # 2. Profile HR dataset containing PII: raw emails and names must be masked
    hr_result = _call_json(
        server,
        "profile_dataset",
        {"file_path": str(BENCHMARKS_DIR / "03_hr_privacy_dups.csv")},
    )
    assert "email" in hr_result["pii_redacted_columns"]
    assert "full_name" in hr_result["pii_redacted_columns"]

    serialized = json.dumps(hr_result)
    assert "maria.papadopoulou@example.com" not in serialized
    assert "Maria Papadopoulou" not in serialized


def test_assess_data_quality_clinical_and_clean_control():
    server = _make_server((BENCHMARKS_DIR,))

    # Clinical patients CSV has missing age, non-numeric blood_pressure, and temporal issues
    clinical = _call_json(
        server,
        "assess_data_quality",
        {"file_path": str(BENCHMARKS_DIR / "02_clinical_patients.csv")},
    )
    summary = clinical["summary"]
    assert summary["columns_with_missing"] >= 1
    assert summary["validity_issues_count"] >= 1
    assert summary["temporal_issues_count"] >= 1
    assert clinical["dimensions"]["temporal"]["temporal_issues_found"] is True

    # Clean control CSV must report zero issues across every checked dimension
    clean = _call_json(
        server,
        "assess_data_quality",
        {"file_path": str(BENCHMARKS_DIR / "04_clean_control.csv")},
    )
    assert clean["summary"]["columns_with_missing"] == 0
    assert clean["summary"]["exact_duplicate_rows"] == 0
    assert clean["summary"]["validity_issues_count"] == 0
    assert clean["summary"]["consistency_issues_count"] == 0
    assert clean["summary"]["temporal_issues_count"] == 0


def test_detect_pii_flags_hr_columns_and_redacts_examples():
    server = _make_server((BENCHMARKS_DIR,))

    result = _call_json(
        server,
        "detect_pii",
        {"file_path": str(BENCHMARKS_DIR / "03_hr_privacy_dups.csv")},
    )
    assert result["pii_detected"] is True
    assert result["examples_redacted"] is True
    assert "email" in result["flagged_columns"]
    assert "full_name" in result["flagged_columns"]

    serialized = json.dumps(result)
    assert "maria.papadopoulou@example.com" not in serialized
    assert "nikos.georgiou@example.com" not in serialized
    assert "Maria Papadopoulou" not in serialized


def test_security_guards_and_file_validation(tmp_path: Path):
    allowed_dir = tmp_path / "allowed"
    secret_dir = tmp_path / "secret"
    allowed_dir.mkdir()
    secret_dir.mkdir()

    valid_csv = allowed_dir / "ok.csv"
    valid_csv.write_text("id,age\n1,25\n2,30\n", encoding="utf-8")

    secret_csv = secret_dir / "private.csv"
    secret_csv.write_text("id,ssn\n1,123456\n", encoding="utf-8")

    txt_file = allowed_dir / "notes.txt"
    txt_file.write_text("not a csv", encoding="utf-8")

    empty_csv = allowed_dir / "empty.csv"
    empty_csv.write_text("", encoding="utf-8")

    dup_header_csv = allowed_dir / "dup_headers.csv"
    dup_header_csv.write_text("age,age\n10,20\n", encoding="utf-8")

    # 1. Fail-closed when no allowed directories are configured
    unconfigured = _make_server(())
    res_no_dirs = _call_json(unconfigured, "profile_dataset", {"file_path": str(valid_csv)})
    assert res_no_dirs["error_type"] == "access_denied"

    server = _make_server((allowed_dir,))

    # 2. Direct path outside allowed directory
    res_outside = _call_json(server, "profile_dataset", {"file_path": str(secret_csv)})
    assert res_outside["error_type"] == "access_denied"

    # 3. Path traversal using ../ segments
    traversal_path = str(allowed_dir / ".." / "secret" / "private.csv")
    res_traversal = _call_json(server, "profile_dataset", {"file_path": traversal_path})
    assert res_traversal["error_type"] == "access_denied"

    # 4. Unsupported extension
    res_ext = _call_json(server, "profile_dataset", {"file_path": str(txt_file)})
    assert res_ext["error_type"] == "invalid_dataset"

    # 5. Empty CSV
    res_empty = _call_json(server, "profile_dataset", {"file_path": str(empty_csv)})
    assert res_empty["error_type"] == "invalid_dataset"

    # 6. Duplicate CSV header
    res_dup = _call_json(server, "profile_dataset", {"file_path": str(dup_header_csv)})
    assert res_dup["error_type"] == "invalid_dataset"

    # 7. Oversized CSV rejected before parsing
    big_csv = allowed_dir / "big.csv"
    big_csv.write_text("id,val\n" + ("1,1234567890\n" * 200), encoding="utf-8")
    tiny_limit_server = _make_server((allowed_dir,), max_file_mb=0.0001)
    res_big = _call_json(tiny_limit_server, "profile_dataset", {"file_path": str(big_csv)})
    assert res_big["error_type"] == "file_too_large"


def test_stdio_end_to_end_handshake_and_tool_call():
    async def _run_stdio_client():
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([str(AI_AGENT_DIR), str(MCP_SRC_DIR)])

        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "raise_mcp.cli", "--allowed-dir", str(BENCHMARKS_DIR)],
            env=env,
        )

        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                init_result = await session.initialize()
                assert init_result.server_info.name == "raise-data-quality"

                tools_result = await session.list_tools()
                names = {t.name for t in tools_result.tools}
                assert names == {
                    "profile_dataset",
                    "assess_data_quality",
                    "detect_anomalies",
                    "detect_pii",
                    "query_dataset",
                    "generate_quality_report",
                    "validate_schema",
                    "preview_cleaning",
                }

                call_result = await session.call_tool(
                    "profile_dataset",
                    {"file_path": str(BENCHMARKS_DIR / "04_clean_control.csv")},
                )
                assert call_result.is_error is False
                payload = (
                    call_result.structured_content
                    if call_result.structured_content is not None
                    else json.loads(call_result.content[0].text)
                )
                assert payload["dataset"]["file_name"] == "04_clean_control.csv"
                assert payload["dataset"]["row_count"] == 20
                assert payload["dataset"]["column_count"] == 5

    asyncio.run(_run_stdio_client())
