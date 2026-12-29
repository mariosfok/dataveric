"""Phase 5 comprehensive tests: installed CLI, 25k-row CSV, edge cases, and contracts."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from raise_mcp import __version__
from raise_mcp.config import McpServerConfig
from raise_mcp.security import PathAccessError, validate_dataset_path
from raise_mcp.server import create_mcp_server

REPO_ROOT = Path(__file__).resolve().parents[2]
BENCHMARKS_DIR = REPO_ROOT / "benchmarks"
EXAMPLES_DIR = REPO_ROOT / "dataveric-mcp" / "examples"

EXPECTED_TOOLS = {
    "profile_dataset",
    "assess_data_quality",
    "detect_anomalies",
    "detect_pii",
    "query_dataset",
    "generate_quality_report",
    "validate_schema",
    "preview_cleaning",
}


def _find_installed_cli() -> str:
    """Locate the installed `dataveric-mcp` console script inside the current Python env."""
    scripts_dir = Path(sys.executable).parent
    for candidate_name in ("dataveric-mcp.exe", "dataveric-mcp"):
        candidate = scripts_dir / candidate_name
        if candidate.exists():
            return str(candidate)
    return "dataveric-mcp"


def _make_server(allowed_dirs: tuple[Path, ...], max_file_mb: float = 50.0):
    return create_mcp_server(
        McpServerConfig(
            allowed_dirs=allowed_dirs,
            max_file_mb=max_file_mb,
            redact_pii=True,
        )
    )


def _call_json(server, tool_name: str, arguments: dict) -> dict:
    result = asyncio.run(server.call_tool(tool_name, arguments))
    assert result.is_error is False, f"Unexpected tool error: {result}"
    if result.structured_content is not None:
        return result.structured_content
    return json.loads(result.content[0].text)


def test_installed_cli_version_and_stdio_without_pythonpath():
    cli_path = _find_installed_cli()

    # Strip PYTHONPATH so this proves the editable/installed package resolves on its own.
    clean_env = {k: v for k, v in os.environ.items() if k.upper() != "PYTHONPATH"}

    version_proc = subprocess.run(
        [cli_path, "--version"],
        env=clean_env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert version_proc.returncode == 0
    assert f"dataveric-mcp {__version__}" in version_proc.stdout

    async def _handshake():
        params = StdioServerParameters(
            command=cli_path,
            args=["--allowed-dir", str(BENCHMARKS_DIR)],
            env=clean_env,
        )
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                init = await session.initialize()
                assert init.server_info.name == "dataveric"

                tools = await session.list_tools()
                assert {t.name for t in tools.tools} == EXPECTED_TOOLS

                res = await session.call_tool(
                    "assess_data_quality",
                    {"file_path": str(BENCHMARKS_DIR / "04_clean_control.csv")},
                )
                assert res.is_error is False
                payload = (
                    res.structured_content
                    if res.structured_content is not None
                    else json.loads(res.content[0].text)
                )
                assert payload["dataset"]["file_name"] == "04_clean_control.csv"
                assert payload["summary"]["columns_with_missing"] == 0
                assert payload["summary"]["exact_duplicate_rows"] == 0

    asyncio.run(_handshake())


def test_large_dataset_25k_rows_all_tools_and_pii_redaction(tmp_path: Path):
    large_csv = tmp_path / "large_research_25k.csv"
    header = "record_id,score,email,category\n"
    rows: list[str] = []
    for i in range(1, 25001):
        # Inject one duplicate pair, missing scores, extreme outliers, and real-format emails.
        rec_id = "R00001" if i == 2 else f"R{i:05d}"
        if i == 2:
            # Match row 1 exactly (48.0 + (1 % 7) * 0.5 = 48.5, odd index -> cat "B").
            score = "48.5"
            email = "user1@research.example.org"
            cat = "B"
        elif i in (100, 200):
            score = ""
            email = f"user{i}@research.example.org"
            cat = "B"
        elif i == 500:
            score = "99999.0"
            email = "user500@research.example.org"
            cat = "A"
        else:
            score = f"{48.0 + (i % 7) * 0.5:.1f}"
            email = f"user{i}@research.example.org"
            cat = "A" if i % 2 == 0 else "B"
        rows.append(f"{rec_id},{score},{email},{cat}\n")

    large_csv.write_text(header + "".join(rows), encoding="utf-8")

    server = _make_server((tmp_path,))
    path_str = str(large_csv)
    sentinel_email = "user1@research.example.org"

    # 1. profile_dataset
    profile = _call_json(server, "profile_dataset", {"file_path": path_str})
    assert profile["dataset"]["row_count"] == 25000
    assert "email" in profile["pii_redacted_columns"]
    assert sentinel_email not in json.dumps(profile)

    # 2. assess_data_quality
    dq = _call_json(server, "assess_data_quality", {"file_path": path_str})
    assert dq["dataset"]["row_count"] == 25000
    assert dq["summary"]["columns_with_missing"] == 1
    assert dq["summary"]["exact_duplicate_rows"] == 1

    # 3. detect_anomalies
    anom = _call_json(server, "detect_anomalies", {"file_path": path_str})
    assert "score" in anom["affected_columns"]
    assert 500 in anom["affected_rows_sample"]

    # 4. detect_pii
    pii = _call_json(server, "detect_pii", {"file_path": path_str})
    assert pii["pii_detected"] is True
    assert pii["examples_redacted"] is True
    assert "email" in pii["flagged_columns"]
    assert sentinel_email not in json.dumps(pii)

    # 5. query_dataset hard cap
    queried = _call_json(
        server,
        "query_dataset",
        {"file_path": path_str, "offset": 0, "limit": 500},
    )
    assert queried["total_rows"] == 25000
    assert queried["returned_rows_count"] == 50
    assert queried["has_more"] is True
    assert sentinel_email not in json.dumps(queried)

    # 6. generate_quality_report
    report = _call_json(server, "generate_quality_report", {"file_path": path_str})
    assert report["dataset"]["row_count"] == 25000
    assert report["summary"]["pii_detected"] is True
    assert report["summary"]["findings_by_dimension"]["completeness"] >= 1
    assert report["summary"]["findings_by_dimension"]["uniqueness"] >= 1
    assert report["summary"]["findings_by_dimension"]["plausibility"] >= 1
    assert report["summary"]["findings_by_dimension"]["privacy"] >= 1
    assert sentinel_email not in json.dumps(report)


def test_csv_encoding_quoted_headers_and_read_only_guarantee(tmp_path: Path):
    # Latin-1 encoded CSV (non-UTF-8 byte for 'é').
    latin1_csv = tmp_path / "latin1.csv"
    latin1_csv.write_bytes("id,label\n1,caf\xe9\n2,na\xefve\n".encode("latin-1"))

    # Quoted header containing a comma.
    quoted_csv = tmp_path / "quoted.csv"
    quoted_csv.write_text('"Last, First",Score\n"Doe, Jane",92.5\n"Roe, John",88.0\n', encoding="utf-8")

    server = _make_server((tmp_path,))

    latin_profile = _call_json(server, "profile_dataset", {"file_path": str(latin1_csv)})
    assert latin_profile["dataset"]["row_count"] == 2
    assert latin_profile["dataset"]["column_count"] == 2

    quoted_profile = _call_json(server, "profile_dataset", {"file_path": str(quoted_csv)})
    col_names = [col["column"] for col in quoted_profile["columns"]]
    assert col_names == ["Last, First", "Score"]

    # Confirm all 6 file-only tools never modify the CSV bytes or mtime on disk.
    raw_before = quoted_csv.read_bytes()
    mtime_before = quoted_csv.stat().st_mtime_ns
    for tool_name in (
        "profile_dataset",
        "assess_data_quality",
        "detect_anomalies",
        "detect_pii",
        "query_dataset",
        "generate_quality_report",
    ):
        _call_json(server, tool_name, {"file_path": str(quoted_csv)})
    assert quoted_csv.read_bytes() == raw_before
    assert quoted_csv.stat().st_mtime_ns == mtime_before


def test_path_edge_cases_and_symlink_escape(tmp_path: Path, monkeypatch):
    allowed_dir = tmp_path / "allowed"
    secret_dir = tmp_path / "secret"
    allowed_dir.mkdir()
    secret_dir.mkdir()

    valid_csv = allowed_dir / "valid.csv"
    valid_csv.write_text("id,val\n1,10\n", encoding="utf-8")

    secret_csv = secret_dir / "secret.csv"
    secret_csv.write_text("id,val\n1,99\n", encoding="utf-8")

    docx_file = allowed_dir / "notes.docx"
    docx_file.write_bytes(b"placeholder")

    server = _make_server((allowed_dir,))

    # 1. Directory path instead of file.
    dir_res = _call_json(server, "profile_dataset", {"file_path": str(allowed_dir)})
    assert dir_res["error_type"] == "access_denied"

    # 2. Null-byte injection in path.
    null_res = _call_json(server, "profile_dataset", {"file_path": "bad\x00.csv"})
    assert null_res["error_type"] == "access_denied"

    # 3. Missing file inside allowed directory.
    missing_res = _call_json(
        server,
        "profile_dataset",
        {"file_path": str(allowed_dir / "does_not_exist.csv")},
    )
    assert missing_res["error_type"] == "file_not_found"

    # 4. Unsupported .docx extension gives clear supported-formats message.
    docx_res = _call_json(server, "profile_dataset", {"file_path": str(docx_file)})
    assert docx_res["error_type"] == "invalid_dataset"
    assert ".csv" in docx_res["error"].lower()
    assert ".xlsx" in docx_res["error"].lower()

    # 5. Symlink escape (use real symlink when OS allows, else simulate Path.resolve).
    link_path = allowed_dir / "escape_link.csv"
    try:
        link_path.symlink_to(secret_csv)
    except OSError:
        real_resolve = Path.resolve

        def _fake_resolve(self: Path, strict: bool = False) -> Path:
            if self.name == "escape_link.csv":
                return secret_csv
            return real_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "resolve", _fake_resolve)

    try:
        validate_dataset_path(str(link_path), (allowed_dir,))
        raise AssertionError("Expected PathAccessError for symlink escaping allowed_dir")
    except PathAccessError as error:
        assert "--allowed-dir" in str(error)


def test_structured_output_contracts_and_client_config_examples():
    server = _make_server((BENCHMARKS_DIR,))
    iris_path = str(BENCHMARKS_DIR / "01_iris_semantic.csv")

    required_keys_by_tool = {
        "profile_dataset": {"dataset", "scan_metadata", "columns", "pii_redacted_columns"},
        "assess_data_quality": {"dataset", "summary", "dimensions", "duplicates", "columns"},
        "detect_anomalies": {
            "dataset",
            "methods_used",
            "affected_columns",
            "column_results",
            "classification_note",
        },
        "detect_pii": {
            "dataset",
            "pii_detected",
            "flagged_columns",
            "findings",
            "examples_redacted",
        },
        "query_dataset": {
            "dataset",
            "total_rows",
            "matching_rows_count",
            "offset",
            "limit",
            "has_more",
            "rows",
        },
        "generate_quality_report": {
            "dataset",
            "summary",
            "findings",
            "recommendations",
            "tools_executed",
            "generation_mode",
        },
    }

    for tool_name, expected_keys in required_keys_by_tool.items():
        payload = _call_json(server, tool_name, {"file_path": iris_path})
        missing = expected_keys - set(payload.keys())
        assert not missing, f"{tool_name} missing keys: {missing}"

    # Verify contract for v0.2.0 tools (validate_schema + preview_cleaning).
    schema_payload = _call_json(
        server,
        "validate_schema",
        {
            "file_path": str(BENCHMARKS_DIR / "03_hr_privacy_dups.csv"),
            "schema_path": str(BENCHMARKS_DIR / "03_hr_privacy_dups.madmp.json"),
        },
    )
    assert {
        "dataset",
        "schema_file",
        "summary",
        "schema_validation",
        "fair_metadata",
        "privacy_compliance",
    } <= set(schema_payload.keys())

    preview_payload = _call_json(
        server,
        "preview_cleaning",
        {
            "file_path": iris_path,
            "column": "Species",
            "operation": "lowercase",
        },
    )
    assert {
        "dataset",
        "non_destructive_guarantee",
        "rows_changed_count",
        "before_after_sample",
        "pii_redacted",
    } <= set(preview_payload.keys())

    # Verify all bundled client config templates are valid JSON referencing `dataveric-mcp`.
    for filename, root_key in (
        ("cursor-mcp.json", "mcpServers"),
        ("claude_desktop_config.json", "mcpServers"),
        ("vscode-mcp.json", "servers"),
    ):
        config_path = EXAMPLES_DIR / filename
        data = json.loads(config_path.read_text(encoding="utf-8"))
        entry = data[root_key]["dataveric"]
        assert entry["command"] == "dataveric-mcp"
        assert "--allowed-dir" in entry["args"]
