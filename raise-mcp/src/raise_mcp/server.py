"""Standalone RAISE MCP Server built on the official Python MCP SDK v2 (`MCPServer`).

Exposes six local read-only RAISE Data Quality tools:
  - profile_dataset
  - assess_data_quality
  - detect_anomalies
  - detect_pii
  - query_dataset
  - generate_quality_report

All computations run locally via `raise_dq_core` with zero FastAPI, Spring Boot,
PostgreSQL, or external LLM dependencies.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Callable

import pandas as pd
from mcp.server.mcpserver import MCPServer

from raise_dq_core.loader import DatasetLoadError, DatasetTooLargeError
from raise_dq_core.reporting import (
    detect_anomalies_across_columns,
    generate_deterministic_quality_report,
)
from raise_dq_core.tools import privacy, profiling, quality, support, temporal
from raise_dq_core.tools.core import to_json_safe

from . import __version__
from .config import McpServerConfig
from .dataset_manager import DatasetManager
from .security import PathAccessError

SERVER_INSTRUCTIONS = (
    "RAISE AI Data Quality local MCP server. "
    "All tools operate read-only on local CSV datasets inside explicitly authorized directories. "
    "Never ask users to upload raw datasets to external services. "
    "PII values are masked by default to protect privacy."
)


def _error_response(error_type: str, message: str) -> dict[str, Any]:
    """Return a consistent structured error payload without crashing STDIO transport."""
    return {
        "error": message,
        "error_type": error_type,
    }


async def _run_tool_safely(
    manager: DatasetManager,
    file_path: str,
    operation: Callable[[Path, pd.DataFrame], dict[str, Any]],
) -> dict[str, Any]:
    """Load the dataset and run a synchronous pandas operation off the event loop."""

    def _execute() -> dict[str, Any]:
        resolved_path, df = manager.load(file_path)
        return to_json_safe(operation(resolved_path, df))

    try:
        return await asyncio.to_thread(_execute)
    except PathAccessError as error:
        return _error_response("access_denied", str(error))
    except FileNotFoundError as error:
        return _error_response("file_not_found", str(error))
    except DatasetTooLargeError as error:
        return _error_response("file_too_large", str(error))
    except DatasetLoadError as error:
        return _error_response("invalid_dataset", str(error))
    except Exception as error:
        return _error_response("internal_error", f"Tool execution failed: {error}")


def _redact_profile_columns(
    profiles: list[dict[str, Any]],
    pii_type_by_column: dict[str, str],
) -> None:
    """Mask sample values and top categorical values for columns flagged as potential PII."""
    for profile in profiles:
        col_name = profile.get("column")
        pii_type = pii_type_by_column.get(str(col_name))
        if not pii_type:
            continue

        # Mask preview samples on PII-flagged columns.
        if isinstance(profile.get("sample_values"), list):
            profile["sample_values"] = [
                privacy.mask_pii_value(val, pii_type)
                for val in profile["sample_values"]
            ]

        # Mask top frequent values inside categorical summaries as well.
        cat_summary = profile.get("categorical_summary")
        if isinstance(cat_summary, dict) and isinstance(cat_summary.get("top_values"), list):
            for entry in cat_summary["top_values"]:
                if isinstance(entry, dict) and "value" in entry:
                    entry["value"] = privacy.mask_pii_value(entry["value"], pii_type)


def create_mcp_server(config: McpServerConfig) -> MCPServer:
    """Create and configure a RAISE `MCPServer` instance with all 6 initial tools."""
    manager = DatasetManager(config)
    mcp = MCPServer(
        name="raise-data-quality",
        title="RAISE Data Quality",
        description=(
            "Local read-only profiling, data quality assessment, anomaly detection, "
            "PII scanning, safe row querying, and JSON reporting tools from RAISE."
        ),
        instructions=SERVER_INSTRUCTIONS,
        version=__version__,
    )

    @mcp.tool()
    async def profile_dataset(
        file_path: str,
        columns: list[str] | None = None,
    ) -> dict[str, Any]:
        """Profile a local CSV dataset: dimensions, inferred column types, missing values,
        basic numeric/datetime statistics, unique counts, and top values.

        Sample values for columns flagged as potential PII are masked automatically.
        """

        def _run(resolved_path: Path, df: pd.DataFrame) -> dict[str, Any]:
            overview = profiling.dataset_overview(df)
            if "error" in overview:
                return overview

            detailed = profiling.profile_columns(df, columns=columns)
            if "error" in detailed:
                return detailed

            # Collect column-level scan metadata cleanly.
            scan_metadata = {
                key: detailed[key]
                for key in (
                    "total_dataset_columns",
                    "evaluated_columns_count",
                    "columns_truncated",
                    "max_columns_scan_limit",
                    "analysis_scope",
                    "scope_note",
                )
                if key in detailed
            }

            profiles = detailed.get("profiles", [])
            pii_redacted_columns: list[str] = []

            if config.redact_pii:
                pii_result = privacy.detect_pii(df, columns=columns, redact_examples=True)
                pii_type_by_column: dict[str, str] = {}
                for finding in pii_result.get("findings", []):
                    col_name = str(finding.get("column", ""))
                    if col_name and col_name not in pii_type_by_column:
                        pii_type_by_column[col_name] = str(finding.get("pii_type", "generic"))
                if pii_type_by_column:
                    _redact_profile_columns(profiles, pii_type_by_column)
                    pii_redacted_columns = sorted(pii_type_by_column.keys())

            return {
                "dataset": {
                    "file_name": resolved_path.name,
                    "row_count": overview["row_count"],
                    "column_count": overview["column_count"],
                    "total_cells": overview["total_cells"],
                    "missing_cells": overview["missing_cells"],
                    "missing_percentage": overview["missing_percentage"],
                    "complete_rows": overview["complete_rows"],
                    "complete_rows_percentage": overview["complete_rows_percentage"],
                    "duplicate_rows": overview["duplicate_rows"],
                    "duplicate_rows_percentage": overview["duplicate_rows_percentage"],
                },
                "scan_metadata": scan_metadata,
                "columns": profiles,
                "pii_redacted_columns": pii_redacted_columns,
            }

        return await _run_tool_safely(manager, file_path, _run)

    @mcp.tool()
    async def assess_data_quality(
        file_path: str,
        columns: list[str] | None = None,
    ) -> dict[str, Any]:
        """Run deterministic RAISE data quality checks across Completeness, Uniqueness,
        Validity, Consistency, and Temporal consistency on a local CSV dataset.
        """

        def _run(resolved_path: Path, df: pd.DataFrame) -> dict[str, Any]:
            dq = quality.assess_data_quality(df, columns=columns)
            if "error" in dq:
                return dq

            duplicates = quality.detect_duplicates(df)
            temporal_report = temporal.check_temporal_consistency(df, columns=columns)

            dims = dq.get("dimensions", {})
            completeness = dims.get("completeness", {})
            validity = dims.get("validity", {})
            consistency = dims.get("consistency", {})
            temporal_issues_count = (
                int(temporal_report.get("issues_count", 0))
                if isinstance(temporal_report, dict) and "error" not in temporal_report
                else 0
            )

            return {
                "dataset": {
                    "file_name": resolved_path.name,
                    "row_count": dq.get("row_count", len(df)),
                    "column_count": len(df.columns),
                },
                "summary": {
                    "columns_with_missing": int(completeness.get("columns_with_missing_count", 0)),
                    "exact_duplicate_rows": int(dq.get("exact_duplicate_rows", 0)),
                    "validity_issues_count": int(validity.get("issues_count", 0)),
                    "consistency_issues_count": int(consistency.get("issues_count", 0)),
                    "temporal_issues_count": temporal_issues_count,
                },
                "dimensions": {
                    **dims,
                    "temporal": temporal_report,
                },
                "duplicates": duplicates,
                "columns": dq.get("columns", []),
            }

        return await _run_tool_safely(manager, file_path, _run)

    @mcp.tool()
    async def detect_pii(
        file_path: str,
        columns: list[str] | None = None,
    ) -> dict[str, Any]:
        """Scan a local CSV dataset for potential Personally Identifiable Information (PII),
        including emails, phone numbers, IBANs, IPv4 addresses, and identifier column names.

        Example values are masked by default so sensitive records are not exposed.
        """

        def _run(resolved_path: Path, df: pd.DataFrame) -> dict[str, Any]:
            result = privacy.detect_pii(
                df,
                columns=columns,
                redact_examples=config.redact_pii,
            )
            if "error" in result:
                return result

            return {
                "dataset": {
                    "file_name": resolved_path.name,
                    "row_count": len(df),
                },
                "pii_detected": result["pii_detected"],
                "flagged_columns_count": result["flagged_columns_count"],
                "flagged_columns": result["flagged_columns"],
                "findings": result["findings"],
                "examples_redacted": bool(result.get("examples_redacted", False)),
                "privacy_note": (
                    "Matched values are masked to prevent exposing sensitive data to external AI clients."
                    if config.redact_pii
                    else "PII redaction is disabled."
                ),
            }

        return await _run_tool_safely(manager, file_path, _run)

    @mcp.tool()
    async def detect_anomalies(
        file_path: str,
        columns: list[str] | None = None,
        methods: list[str] | None = None,
        iqr_multiplier: float = 1.5,
        modified_z_threshold: float = 3.5,
        limit_per_column: int = 20,
    ) -> dict[str, Any]:
        """Detect statistical anomalies in numeric columns of a local CSV dataset
        using IQR and/or Modified Z-score (MAD) methods, with statistical explanations
        and affected 1-based row indices.
        """

        def _run(resolved_path: Path, df: pd.DataFrame) -> dict[str, Any]:
            result = detect_anomalies_across_columns(
                df,
                columns=columns,
                methods=methods,
                iqr_multiplier=iqr_multiplier,
                modified_z_threshold=modified_z_threshold,
                limit_per_column=limit_per_column,
            )
            if "error" in result:
                return result
            return {
                "dataset": {
                    "file_name": resolved_path.name,
                    "row_count": len(df),
                    "column_count": len(df.columns),
                },
                **result,
            }

        return await _run_tool_safely(manager, file_path, _run)

    @mcp.tool()
    async def query_dataset(
        file_path: str,
        columns: list[str] | None = None,
        filter_column: str | None = None,
        condition: str | None = None,
        value: str | float | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Retrieve a paginated, optionally filtered slice of rows and columns from
        a local CSV dataset (maximum 50 rows per call).

        Supported conditions: is_missing, not_missing, equals, not_equals, contains,
        greater_than, less_than, is_non_numeric. Values in PII-flagged columns are
        masked automatically.
        """

        def _run(resolved_path: Path, df: pd.DataFrame) -> dict[str, Any]:
            result = support.query_dataset_rows(
                df,
                columns=columns,
                filter_column=filter_column,
                condition=condition,
                value=value,
                offset=offset,
                limit=limit,
            )
            if "error" in result:
                return result

            pii_redacted_columns: list[str] = []
            if config.redact_pii and result.get("rows"):
                selected_cols = result.get("selected_columns") or []
                pii_result = privacy.detect_pii(df, columns=selected_cols, redact_examples=True)
                pii_type_by_column: dict[str, str] = {}
                for finding in pii_result.get("findings") or []:
                    col_name = str(finding.get("column") or "")
                    if col_name and col_name not in pii_type_by_column:
                        pii_type_by_column[col_name] = str(finding.get("pii_type") or "generic")

                # Mask any PII cell values before returning rows to the MCP client.
                if pii_type_by_column:
                    for row_entry in result["rows"]:
                        data = row_entry.get("data")
                        if not isinstance(data, dict):
                            continue
                        for col_name, pii_type in pii_type_by_column.items():
                            if col_name in data:
                                data[col_name] = privacy.mask_pii_value(data[col_name], pii_type)
                    pii_redacted_columns = sorted(pii_type_by_column.keys())

            return {
                "dataset": {
                    "file_name": resolved_path.name,
                },
                **result,
                "pii_redacted_columns": pii_redacted_columns,
            }

        return await _run_tool_safely(manager, file_path, _run)

    @mcp.tool()
    async def generate_quality_report(
        file_path: str,
        columns: list[str] | None = None,
    ) -> dict[str, Any]:
        """Generate a comprehensive, deterministic JSON data quality report for a local
        CSV dataset without sending data to any external LLM.

        Includes findings across completeness, validity, uniqueness, consistency,
        plausibility, and privacy (PII masked by default), with severity levels,
        affected columns/rows, and actionable recommendations.
        """

        def _run(resolved_path: Path, df: pd.DataFrame) -> dict[str, Any]:
            return generate_deterministic_quality_report(
                df,
                file_name=resolved_path.name,
                columns=columns,
                redact_pii=config.redact_pii,
            )

        return await _run_tool_safely(manager, file_path, _run)

    return mcp
