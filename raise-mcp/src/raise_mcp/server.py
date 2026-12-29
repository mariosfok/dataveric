"""Standalone RAISE MCP Server built on the official Python MCP SDK v2 (`MCPServer`).

Exposes eight local read-only RAISE Data Quality tools:
  - profile_dataset
  - assess_data_quality
  - detect_anomalies
  - detect_pii
  - query_dataset
  - generate_quality_report
  - validate_schema
  - preview_cleaning

Supports CSV and Excel (`.xlsx`) datasets via `raise_dq_core` with zero FastAPI,
Spring Boot, PostgreSQL, or external LLM dependencies.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Callable

import pandas as pd
from mcp.server.mcpserver import MCPServer

from raise_dq_core.loader import DatasetLoadError, DatasetTooLargeError
from raise_dq_core.reporting import (
    detect_anomalies_across_columns,
    generate_deterministic_quality_report,
)
from raise_dq_core.tools import cleaning, fair, privacy, profiling, quality, support, temporal
from raise_dq_core.tools.core import to_json_safe

from . import __version__
from .config import McpServerConfig
from .dataset_manager import DatasetManager
from .security import PathAccessError, validate_json_path

SERVER_INSTRUCTIONS = (
    "RAISE AI Data Quality local MCP server (v" + __version__ + "). "
    "All tools operate read-only on local CSV and Excel (.xlsx) datasets inside explicitly "
    "authorized directories. Never ask users to upload raw datasets to external services. "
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


def _load_json_object(
    raw_path: str,
    allowed_dirs: tuple[Path, ...],
    max_mb: float = 5.0,
) -> tuple[Path, dict[str, Any]]:
    """Load a local `.json` schema or metadata document read-only inside allowed dirs."""
    resolved = validate_json_path(raw_path, allowed_dirs)
    max_bytes = int(max_mb * 1024 * 1024)
    file_size = resolved.stat().st_size
    if file_size == 0:
        raise DatasetLoadError(f"JSON file '{resolved.name}' is empty.")
    if file_size > max_bytes:
        raise DatasetTooLargeError(f"JSON file exceeds the {max_mb} MB limit.")

    try:
        parsed = json.loads(resolved.read_text(encoding="utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise DatasetLoadError(f"Invalid JSON in '{resolved.name}': {error}") from error

    if not isinstance(parsed, dict):
        raise DatasetLoadError(f"JSON file '{resolved.name}' must contain a top-level object.")
    return resolved, parsed


def _build_pii_type_map(df: pd.DataFrame, columns: list[str] | None = None) -> dict[str, str]:
    """Return `{column_name: pii_type}` for columns flagged by `privacy.detect_pii`."""
    pii_result = privacy.detect_pii(df, columns=columns, redact_examples=True)
    mapping: dict[str, str] = {}
    for finding in pii_result.get("findings") or []:
        col_name = str(finding.get("column") or "")
        if col_name and col_name not in mapping:
            mapping[col_name] = str(finding.get("pii_type") or "generic")
    return mapping


def create_mcp_server(config: McpServerConfig) -> MCPServer:
    """Create and configure a RAISE `MCPServer` instance with all 8 v0.2.0 tools."""
    manager = DatasetManager(config)
    mcp = MCPServer(
        name="raise-data-quality",
        title="RAISE Data Quality",
        description=(
            "Local read-only profiling, data quality assessment, numeric and categorical "
            "anomaly detection, PII scanning, maDMP/FAIR schema validation, safe row querying, "
            "non-destructive cleaning previews, and JSON reporting for CSV and Excel (.xlsx)."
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
        include_categorical: bool = True,
        rarity_threshold: float = 0.05,
    ) -> dict[str, Any]:
        """Detect statistical anomalies in numeric columns (IQR and/or Modified Z-score)
        and suspected typos or structural pattern outliers in categorical columns of a
        local CSV or Excel (.xlsx) dataset.
        """

        def _run(resolved_path: Path, df: pd.DataFrame) -> dict[str, Any]:
            excluded_cat: set[str] | None = None
            if config.redact_pii and include_categorical:
                excluded_cat = set(_build_pii_type_map(df, columns=columns).keys())

            result = detect_anomalies_across_columns(
                df,
                columns=columns,
                methods=methods,
                iqr_multiplier=iqr_multiplier,
                modified_z_threshold=modified_z_threshold,
                limit_per_column=limit_per_column,
                include_categorical=include_categorical,
                rarity_threshold=rarity_threshold,
                exclude_categorical_columns=excluded_cat,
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

    @mcp.tool()
    async def validate_schema(
        file_path: str,
        schema_path: str,
        metadata_path: str | None = None,
    ) -> dict[str, Any]:
        """Validate a local CSV or Excel (.xlsx) dataset against a local JSON Schema,
        Frictionless Table Schema, or RDA/RAISE maDMP file (`schema_path`).

        Also checks FAIR metadata alignment (optional `metadata_path`) and cross-checks
        detected PII against any maDMP `personal_data` declaration for GDPR conflicts.
        """

        def _run(resolved_path: Path, df: pd.DataFrame) -> dict[str, Any]:
            schema_file, schema_obj = _load_json_object(schema_path, config.allowed_dirs)
            metadata_file_name: str | None = None
            metadata_obj: dict[str, Any] | None = None
            if metadata_path is not None and metadata_path.strip():
                meta_file, metadata_obj = _load_json_object(metadata_path, config.allowed_dirs)
                metadata_file_name = meta_file.name

            schema_res = quality.validate_schema(df, schema=schema_obj)
            fair_res = fair.check_fair_metadata(df, metadata=metadata_obj, schema=schema_obj)
            pii_res = privacy.detect_pii(
                df,
                schema=schema_obj,
                metadata=metadata_obj,
                redact_examples=config.redact_pii,
            )

            # Mask sample values inside schema violations for any PII-flagged column.
            if config.redact_pii and isinstance(schema_res, dict):
                pii_map = {
                    str(f.get("column")): str(f.get("pii_type") or "generic")
                    for f in (pii_res.get("findings") or [])
                    if f.get("column")
                }
                for violation in schema_res.get("violations") or []:
                    col_name = str(violation.get("column") or "")
                    pii_type = pii_map.get(col_name)
                    if not pii_type:
                        continue
                    for key in ("sample_invalid_values", "sample_duplicate_values"):
                        vals = violation.get(key)
                        if isinstance(vals, list):
                            violation[key] = [privacy.mask_pii_value(v, pii_type) for v in vals]

            return {
                "dataset": {
                    "file_name": resolved_path.name,
                    "row_count": len(df),
                    "column_count": len(df.columns),
                },
                "schema_file": schema_file.name,
                "metadata_file": metadata_file_name,
                "summary": {
                    "conformant": bool(schema_res.get("conformant", False)),
                    "rule_violations_count": int(schema_res.get("rule_violations_count", 0)),
                    "missing_required_columns_count": len(
                        schema_res.get("missing_required_columns") or []
                    ),
                    "missing_fair_fields_count": len(
                        fair_res.get("missing_fair_fields") or []
                    ),
                    "pii_detected": bool(pii_res.get("pii_detected", False)),
                    "madmp_compliance_conflict": bool(
                        pii_res.get("madmp_compliance_conflict", False)
                    ),
                },
                "schema_validation": schema_res,
                "fair_metadata": fair_res,
                "privacy_compliance": pii_res,
            }

        return await _run_tool_safely(manager, file_path, _run)

    @mcp.tool()
    async def preview_cleaning(
        file_path: str,
        column: str,
        operation: str,
        replacement_value: str | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Simulate a non-destructive cleaning transformation on one column of a local
        CSV or Excel (.xlsx) dataset and return before/after row comparisons.

        The original file is NEVER modified. Supported operations: trim_whitespace,
        lowercase, uppercase, titlecase, normalize_comma_decimal, coerce_numeric,
        fill_missing_median, fill_missing_mean, fill_missing_mode,
        fill_missing_constant, replace_placeholders_with_null.
        """

        def _run(resolved_path: Path, df: pd.DataFrame) -> dict[str, Any]:
            result = cleaning.preview_cleaning_transformation(
                df,
                column=column,
                operation=operation,
                replacement_value=replacement_value,
                limit=limit,
            )
            if "error" in result:
                return result

            pii_redacted = False
            if config.redact_pii and result.get("before_after_sample"):
                pii_map = _build_pii_type_map(df, columns=[column])
                pii_type = pii_map.get(column)
                if pii_type:
                    for change in result["before_after_sample"]:
                        if change.get("before") is not None:
                            change["before"] = privacy.mask_pii_value(change["before"], pii_type)
                        if change.get("after") is not None:
                            change["after"] = privacy.mask_pii_value(change["after"], pii_type)
                    pii_redacted = True

            return {
                "dataset": {
                    "file_name": resolved_path.name,
                },
                **result,
                "pii_redacted": pii_redacted,
            }

        return await _run_tool_safely(manager, file_path, _run)

    return mcp
