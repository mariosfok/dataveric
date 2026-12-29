"""Higher-level deterministic orchestrators reused by RAISE interfaces.

Provides:
  - `detect_anomalies_across_columns`: runs the existing `detect_numeric_outliers`
    tool across numeric columns using IQR and/or Modified Z-score (MAD) with
    clear statistical explanations.
  - `generate_deterministic_quality_report`: composes the existing read-only
    RAISE tools into a single structured JSON quality report without requiring
    an external LLM server (ideal for local MCP clients).
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from .tools import anomalies, cleaning, privacy, profiling, quality, support, temporal
from .tools.core import (
    build_column_scan_metadata,
    infer_column_type,
    to_json_safe,
    validate_columns,
    validate_dataframe,
)

ALLOWED_ANOMALY_METHODS = ("iqr", "modified_zscore")
_SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}
_DIMENSIONS = (
    "completeness",
    "validity",
    "uniqueness",
    "consistency",
    "plausibility",
    "privacy",
)


def _format_anomaly_explanation(column: str, method: str, result: dict[str, Any]) -> str:
    """Build a concise, factual statistical explanation for one method result."""
    if "error" in result:
        return str(result["error"])

    count = int(result.get("outlier_count", 0))
    params = result.get("parameters") or {}

    if method == "iqr":
        lower = params.get("lower_bound")
        upper = params.get("upper_bound")
        q1 = params.get("q1")
        q3 = params.get("q3")
        iqr = params.get("iqr")
        mult = params.get("multiplier")
        return (
            f"IQR check (Q1={q1}, Q3={q3}, IQR={iqr}, multiplier={mult}) defines normal bounds "
            f"[{lower}, {upper}] for '{column}'; found {count} outlier(s)."
        )

    if result.get("note"):
        return str(result["note"])

    median = params.get("median")
    mad = params.get("mad")
    thresh = params.get("modified_z_threshold")
    return (
        f"Modified Z-score check (median={median}, MAD={mad}, threshold={thresh}) "
        f"flagged {count} outlier(s) in '{column}'."
    )


def detect_anomalies_across_columns(
    df: pd.DataFrame,
    *,
    columns: list[str] | None = None,
    methods: list[str] | tuple[str, ...] | None = None,
    iqr_multiplier: float = 1.5,
    modified_z_threshold: float = 3.5,
    limit_per_column: int = 20,
    include_categorical: bool = True,
    rarity_threshold: float = 0.05,
    exclude_categorical_columns: set[str] | None = None,
) -> dict[str, Any]:
    """Detect univariate statistical anomalies across numeric columns and optional
    typo/pattern anomalies across categorical columns.

    Reuses `anomalies.detect_numeric_outliers` and
    `anomalies.detect_categorical_and_pattern_anomalies` directly so formulas live
    in exactly one place.
    """
    err = validate_dataframe(df)
    if err:
        return {"error": err}

    target_cols, col_err = validate_columns(df, columns)
    if col_err:
        return {"error": col_err}

    requested_methods = (
        list(ALLOWED_ANOMALY_METHODS)
        if methods is None
        else [str(m).lower().strip() for m in methods]
    )
    if not requested_methods:
        return {"error": "At least one anomaly detection method must be specified."}

    invalid_methods = [m for m in requested_methods if m not in ALLOWED_ANOMALY_METHODS]
    if invalid_methods:
        return {
            "error": (
                f"Unsupported method(s): {invalid_methods}. "
                f"Supported methods: {list(ALLOWED_ANOMALY_METHODS)}."
            )
        }

    # Preserve order while removing duplicate method entries.
    norm_methods = list(dict.fromkeys(requested_methods))
    scan_meta = build_column_scan_metadata(df, target_cols, columns)

    analyzed_numeric_columns: list[str] = []
    skipped_non_numeric_columns: list[str] = []
    column_results: list[dict[str, Any]] = []
    affected_columns: list[str] = []
    all_affected_rows: set[int] = set()
    total_outlier_detections = 0

    # Track categorical columns for optional typo and structural pattern checks.
    excluded_cat = exclude_categorical_columns or set()
    categorical_results: list[dict[str, Any]] = []
    categorical_affected_columns: list[str] = []
    row_count = len(df)
    # Adapt rarity threshold gently on small datasets so single-row typos (e.g. 1/12 = 8.3%)
    # are still inspected without flagging balanced categories (e.g. 25%).
    effective_rarity = (
        min(0.15, max(float(rarity_threshold), 1.5 / max(row_count, 1)))
        if row_count < 50
        else float(rarity_threshold)
    )

    for col in target_cols:
        meta = infer_column_type(df[col])
        if meta["inferred_type"] == "categorical" and include_categorical and col not in excluded_cat:
            skipped_non_numeric_columns.append(col)
            cat_raw = anomalies.detect_categorical_and_pattern_anomalies(
                df,
                col,
                rarity_threshold=effective_rarity,
                limit=limit_per_column,
            )
            if "error" not in cat_raw:
                typos = cat_raw.get("potential_typos_near_frequent_categories") or []
                pattern_info = cat_raw.get("pattern_analysis") or {}
                pattern_count = int(pattern_info.get("pattern_outliers_count", 0))
                has_cat_issue = bool(typos) or pattern_count > 0
                if has_cat_issue:
                    categorical_affected_columns.append(col)

                parts: list[str] = []
                if typos:
                    typo_desc = ", ".join(
                        f"'{t['value']}' (similar to '{t['similar_frequent_category']}')"
                        for t in typos[:5]
                    )
                    parts.append(f"Potential typo(s) near frequent categories: {typo_desc}.")
                if pattern_count > 0:
                    parts.append(
                        f"Found {pattern_count} structural pattern outlier(s) deviating from "
                        f"dominant shape '{pattern_info.get('dominant_structural_shape')}'."
                    )
                if not parts:
                    parts.append("No suspected categorical typos or pattern outliers detected.")

                categorical_results.append({
                    "column": col,
                    "anomalies_detected": has_cat_issue,
                    "potential_typos": typos,
                    "pattern_outliers_count": pattern_count,
                    "pattern_outliers_sample": pattern_info.get("pattern_outliers_sample") or [],
                    "rare_values_sample": cat_raw.get("rare_values_sample") or [],
                    "explanation": " ".join(parts),
                })
            continue

        if meta["inferred_type"] != "numeric" or meta.get("subtype") == "binary_numeric":
            skipped_non_numeric_columns.append(col)
            continue

        analyzed_numeric_columns.append(col)
        method_outputs: dict[str, dict[str, Any]] = {}
        row_sets_by_method: dict[str, set[int]] = {}
        col_affected_rows: set[int] = set()

        for method in norm_methods:
            threshold = iqr_multiplier if method == "iqr" else modified_z_threshold
            raw = anomalies.detect_numeric_outliers(
                df,
                col,
                method=method,
                threshold=threshold,
                limit=limit_per_column,
            )
            explanation = _format_anomaly_explanation(col, method, raw)

            if "error" in raw:
                method_outputs[method] = {
                    "outlier_count": 0,
                    "explanation": explanation,
                    "error": raw["error"],
                }
                row_sets_by_method[method] = set()
                continue

            samples = raw.get("outliers_sample") or []
            flagged_rows = {int(item["row_index"]) for item in samples if "row_index" in item}
            count = int(raw.get("outlier_count", 0))
            total_outlier_detections += count
            col_affected_rows.update(flagged_rows)
            row_sets_by_method[method] = flagged_rows

            method_outputs[method] = {
                "outlier_count": count,
                "outlier_percentage": raw.get("outlier_percentage", 0.0),
                "parameters": raw.get("parameters", {}),
                "outliers_sample": samples,
                "explanation": explanation,
            }

        # Track rows flagged by ALL requested methods when more than one method ran.
        consensus_rows: list[int] = []
        if len(norm_methods) > 1 and row_sets_by_method:
            intersection = set.intersection(*row_sets_by_method.values())
            consensus_rows = sorted(intersection)

        if col_affected_rows:
            affected_columns.append(col)
            all_affected_rows.update(col_affected_rows)

        column_results.append({
            "column": col,
            "anomalies_detected": len(col_affected_rows) > 0,
            "affected_rows_count": len(col_affected_rows),
            "affected_row_indices": sorted(col_affected_rows)[:50],
            "consensus_row_indices": consensus_rows[:50],
            "methods": method_outputs,
        })

    return to_json_safe({
        "methods_used": norm_methods,
        "scan_metadata": scan_meta,
        "analyzed_numeric_columns": analyzed_numeric_columns,
        "skipped_non_numeric_columns": skipped_non_numeric_columns,
        "affected_columns": affected_columns,
        "affected_columns_count": len(affected_columns),
        "unique_affected_rows_count": len(all_affected_rows),
        "affected_rows_sample": sorted(all_affected_rows)[:50],
        "total_outlier_detections": total_outlier_detections,
        "column_results": column_results,
        "categorical_affected_columns": categorical_affected_columns,
        "categorical_results": categorical_results,
        "classification_note": (
            "Statistical outliers represent extreme values relative to each column's distribution; "
            "verify domain context before treating them as data entry errors."
        ),
    })


def _mask_evidence_list(
    values: list[Any],
    column: str | None,
    pii_type_by_column: dict[str, str],
    redact_pii: bool,
) -> list[str]:
    """Return string evidence values, masking them whenever the column holds PII."""
    pii_type = pii_type_by_column.get(column or "")
    masked: list[str] = []
    for item in values[:10]:
        text = str(item)
        if redact_pii and pii_type:
            masked.append(privacy.mask_pii_value(text, pii_type))
        else:
            masked.append(text)
    return masked


def _mask_recommendation_examples(
    suggestions: list[dict[str, Any]],
    pii_type_by_column: dict[str, str],
    redact_pii: bool,
) -> list[str]:
    """Extract deduplicated, PII-safe recommendations from `suggest_cleaning_actions`."""
    seen: set[str] = set()
    recs: list[str] = []
    for item in suggestions:
        rec = str(item.get("recommendation") or "").strip()
        if not rec or rec in seen:
            continue
        col = item.get("column")
        # Avoid quoting raw values from PII columns inside recommendation text.
        if redact_pii and col in pii_type_by_column:
            rec = f"Review and standardize or anonymize values in PII-flagged column '{col}'."
            if rec in seen:
                continue
        seen.add(rec)
        recs.append(rec)
    return recs


def generate_deterministic_quality_report(
    df: pd.DataFrame,
    *,
    file_name: str = "dataset.csv",
    columns: list[str] | None = None,
    redact_pii: bool = True,
) -> dict[str, Any]:
    """Synthesize a comprehensive, 100% local JSON Data Quality Report.

    Executes the existing deterministic RAISE tools without any external LLM call
    so MCP clients receive verifiable findings, severity levels, affected columns,
    and actionable recommendations while keeping sensitive data masked.
    """
    err = validate_dataframe(df)
    if err:
        return {"error": err}

    target_cols, col_err = validate_columns(df, columns)
    if col_err:
        return {"error": col_err}

    # Run PII detection BEFORE anomaly checks so sensitive columns are excluded
    # from categorical typo/pattern samples when redact_pii=True.
    overview = profiling.dataset_overview(df)
    dq = quality.assess_data_quality(df, columns=target_cols)
    duplicates = quality.detect_duplicates(df)
    temporal_report = temporal.check_temporal_consistency(df, columns=target_cols)
    pii_report = privacy.detect_pii(df, columns=target_cols, redact_examples=redact_pii)

    # Track PII-flagged columns so evidence from ANY tool can be masked consistently.
    pii_type_by_column: dict[str, str] = {}
    for pii_item in pii_report.get("findings") or []:
        col_name = str(pii_item.get("column") or "")
        if col_name and col_name not in pii_type_by_column:
            pii_type_by_column[col_name] = str(pii_item.get("pii_type") or "generic")

    anomaly_report = detect_anomalies_across_columns(
        df,
        columns=target_cols,
        include_categorical=True,
        exclude_categorical_columns=set(pii_type_by_column.keys()) if redact_pii else None,
    )
    cleaning_report = cleaning.suggest_cleaning_actions(df, columns=target_cols)
    tools_executed = [
        "dataset_overview",
        "assess_data_quality",
        "detect_duplicates",
        "check_temporal_consistency",
        "detect_pii",
        "detect_anomalies_across_columns",
        "suggest_cleaning_actions",
    ]
    relationships_report: dict[str, Any] = {"findings": []}
    if len(df.columns) >= 2:
        relationships_report = support.detect_suspicious_relationships(df)
        tools_executed.append("detect_suspicious_relationships")

    findings: list[dict[str, Any]] = []
    # Deduplicate overlapping issues reported by neighboring tools (e.g. mixed date formats).
    mixed_date_columns_reported: set[str] = set()
    inverted_date_pairs_reported: set[frozenset[str]] = set()

    def _add_finding(
        *,
        dimension: str,
        severity: str,
        column: str | None,
        issue: str,
        affected_rows_count: int,
        sample_row_indices: list[int],
        evidence: list[Any],
        explanation: str,
        recommendation: str,
        source_tool: str,
        already_masked: bool = False,
    ) -> None:
        safe_evidence = (
            [str(e) for e in evidence[:10]]
            if already_masked
            else _mask_evidence_list(evidence, column, pii_type_by_column, redact_pii)
        )
        findings.append({
            "dimension": dimension,
            "severity": severity,
            "column": column,
            "issue": issue,
            "affected_rows_count": int(affected_rows_count),
            "sample_row_indices": [int(r) for r in sample_row_indices[:20]],
            "evidence": safe_evidence,
            "explanation": explanation,
            "recommendation": recommendation,
            "source_tool": source_tool,
        })

    # 1. Privacy findings (examples are already redacted when redact_pii=True).
    for item in pii_report.get("findings") or []:
        col = item.get("column")
        pii_type = str(item.get("pii_type") or "pii")
        method = str(item.get("detection_method") or "pattern")
        severity = "high" if method == "pattern" else "medium"
        _add_finding(
            dimension="privacy",
            severity=severity,
            column=col,
            issue=f"Potential PII ({pii_type}) detected in '{col}'",
            affected_rows_count=int(item.get("count", 0)),
            sample_row_indices=item.get("row_indices") or [],
            evidence=item.get("examples") or [],
            explanation=(
                f"Column '{col}' was flagged by {method} detection for '{pii_type}' "
                f"({item.get('count', 0)} matching row(s), {item.get('percentage', 0)}%)."
            ),
            recommendation=(
                f"Remove, pseudonymize, or encrypt '{col}' before sharing or publishing the dataset."
            ),
            source_tool="detect_pii",
            already_masked=redact_pii,
        )

    # 2. Temporal findings (collected before generic quality checks to avoid duplicates).
    if isinstance(temporal_report, dict) and "error" not in temporal_report:
        for item in temporal_report.get("issues") or []:
            issue_code = item.get("issue")
            col = item.get("column")
            rel_col = item.get("related_column")
            rows = item.get("row_indices") or []
            examples = item.get("examples") or []

            if issue_code == "mixed_date_formats" and col:
                mixed_date_columns_reported.add(str(col))
                _add_finding(
                    dimension="consistency",
                    severity="medium",
                    column=col,
                    issue=f"Mixed date formats in '{col}'",
                    affected_rows_count=sum((item.get("formats") or {}).values()) or len(rows),
                    sample_row_indices=rows,
                    evidence=examples,
                    explanation=f"Multiple date formats appear in '{col}': {item.get('formats')}.",
                    recommendation=f"Standardize all values in '{col}' to ISO 8601 (YYYY-MM-DD).",
                    source_tool="check_temporal_consistency",
                )
            elif issue_code == "inverted_date_range" and col and rel_col:
                inverted_date_pairs_reported.add(frozenset({str(col), str(rel_col)}))
                _add_finding(
                    dimension="consistency",
                    severity="high",
                    column=col,
                    issue=f"Inverted date range: '{col}' precedes '{rel_col}'",
                    affected_rows_count=int(item.get("count", len(rows))),
                    sample_row_indices=rows,
                    evidence=examples,
                    explanation=(
                        f"In {item.get('count', len(rows))} row(s), '{col}' is earlier than '{rel_col}'."
                    ),
                    recommendation=f"Verify and correct chronological ordering between '{rel_col}' and '{col}'.",
                    source_tool="check_temporal_consistency",
                )
            elif issue_code == "implausible_or_future_dates" and col:
                _add_finding(
                    dimension="plausibility",
                    severity="high",
                    column=col,
                    issue=f"Implausible or future dates in '{col}'",
                    affected_rows_count=int(item.get("count", len(rows))),
                    sample_row_indices=rows,
                    evidence=examples,
                    explanation=(
                        f"Column '{col}' contains dates outside {item.get('allowed_year_range')}."
                    ),
                    recommendation=f"Inspect and correct out-of-range dates in '{col}'.",
                    source_tool="check_temporal_consistency",
                )

    # 3. Completeness, Uniqueness, Validity, and Consistency findings from assess_data_quality.
    dims = dq.get("dimensions") or {}
    for item in (dims.get("completeness") or {}).get("details") or []:
        col = item.get("column")
        missing_pct = float(item.get("missing_percentage", 0.0))
        _add_finding(
            dimension="completeness",
            severity="high" if missing_pct >= 20.0 else "medium",
            column=col,
            issue=f"Missing values in '{col}'",
            affected_rows_count=int(item.get("missing_count", 0)),
            sample_row_indices=item.get("row_indices") or [],
            evidence=[],
            explanation=(
                f"Column '{col}' is missing {item.get('missing_count', 0)} value(s) ({missing_pct}%)."
            ),
            recommendation=f"Investigate missing entries in '{col}' before deciding on imputation or filtering.",
            source_tool="assess_data_quality",
        )

    redundant_dups = int(duplicates.get("redundant_duplicate_rows", 0)) if isinstance(duplicates, dict) else 0
    if redundant_dups > 0:
        sample_dup_rows: list[int] = []
        for grp in duplicates.get("duplicate_groups_sample") or []:
            sample_dup_rows.extend(grp.get("row_indices") or [])
        _add_finding(
            dimension="uniqueness",
            severity="high",
            column=None,
            issue=f"Exact duplicate rows detected ({redundant_dups} redundant)",
            affected_rows_count=int(duplicates.get("rows_involved_in_duplicates", redundant_dups)),
            sample_row_indices=sample_dup_rows[:20],
            evidence=[],
            explanation=(
                f"Found {duplicates.get('rows_involved_in_duplicates', redundant_dups)} row(s) participating "
                f"in exact full-row duplicates ({redundant_dups} redundant copy/copies)."
            ),
            recommendation="Review duplicate row groups and remove unintended repeated records.",
            source_tool="detect_duplicates",
        )

    for note in (dims.get("uniqueness") or {}).get("constant_columns_and_notes") or []:
        col = note.get("column")
        _add_finding(
            dimension="uniqueness",
            severity="low",
            column=col,
            issue=f"Constant value column '{col}'",
            affected_rows_count=int(note.get("non_missing_count", 0)),
            sample_row_indices=[],
            evidence=[note.get("single_value", "")],
            explanation=f"Every non-missing value in '{col}' is identical.",
            recommendation=f"Confirm whether '{col}' carries useful information or can be dropped from analysis.",
            source_tool="assess_data_quality",
        )

    for item in (dims.get("validity") or {}).get("details") or []:
        col = item.get("column")
        issue_code = item.get("issue")
        raw_examples = item.get("examples") or {}
        examples = list(raw_examples.keys()) if isinstance(raw_examples, dict) else list(raw_examples)
        if issue_code == "non_numeric_values_in_numeric_column":
            severity = "high"
            title = f"Non-numeric values in numeric column '{col}'"
            rec = f"Clean or convert invalid text entries in '{col}' to valid numbers or explicit nulls."
        elif issue_code == "unparseable_datetime_values":
            severity = "high"
            title = f"Unparseable datetime values in '{col}'"
            rec = f"Fix malformed date strings in '{col}' to match a valid date format."
        else:
            severity = "medium"
            title = f"Suspicious placeholder values in '{col}'"
            rec = f"Verify placeholder tokens in '{col}' and replace them with explicit nulls if they mean missing."

        _add_finding(
            dimension="validity",
            severity=severity,
            column=col,
            issue=title,
            affected_rows_count=int(item.get("count", 0)),
            sample_row_indices=item.get("row_indices") or [],
            evidence=examples,
            explanation=f"Column '{col}' has {item.get('count', 0)} value(s) flagged as '{issue_code}'.",
            recommendation=rec,
            source_tool="assess_data_quality",
        )

    for item in (dims.get("consistency") or {}).get("details") or []:
        col = item.get("column")
        issue_code = item.get("issue")
        if issue_code == "mixed_date_separators" and str(col) in mixed_date_columns_reported:
            continue

        if issue_code == "inconsistent_capitalization":
            examples = [str(group) for group in (item.get("examples") or [])[:5]]
            _add_finding(
                dimension="consistency",
                severity="medium",
                column=col,
                issue=f"Inconsistent capitalization in '{col}'",
                affected_rows_count=int(item.get("variant_groups_count", len(examples))),
                sample_row_indices=[],
                evidence=examples,
                explanation=(
                    f"Found {item.get('variant_groups_count', 0)} group(s) of case variants in '{col}'."
                ),
                recommendation=f"Standardize letter casing in '{col}' to a single canonical label per category.",
                source_tool="assess_data_quality",
            )
        elif issue_code == "comma_decimal_separator":
            _add_finding(
                dimension="consistency",
                severity="medium",
                column=col,
                issue=f"Comma decimal separators in '{col}'",
                affected_rows_count=int(item.get("count", 0)),
                sample_row_indices=item.get("row_indices") or [],
                evidence=item.get("examples") or [],
                explanation=f"Column '{col}' contains {item.get('count', 0)} value(s) using comma decimals.",
                recommendation=f"Normalize decimal separators in '{col}' to standard dot notation.",
                source_tool="assess_data_quality",
            )
        elif issue_code == "mixed_date_separators":
            _add_finding(
                dimension="consistency",
                severity="medium",
                column=col,
                issue=f"Mixed date separators in '{col}'",
                affected_rows_count=0,
                sample_row_indices=[],
                evidence=item.get("examples") or [],
                explanation=str(item.get("details") or "Mixed date separators detected."),
                recommendation=f"Standardize all date strings in '{col}' to ISO 8601 (YYYY-MM-DD).",
                source_tool="assess_data_quality",
            )
        elif issue_code == "leading_or_trailing_whitespace":
            _add_finding(
                dimension="consistency",
                severity="low",
                column=col,
                issue=f"Leading or trailing whitespace in '{col}'",
                affected_rows_count=int(item.get("count", 0)),
                sample_row_indices=[],
                evidence=[],
                explanation=f"Column '{col}' has {item.get('count', 0)} cell(s) padded with extra whitespace.",
                recommendation=f"Trim leading and trailing spaces in '{col}'.",
                source_tool="assess_data_quality",
            )

    # 4. Cross-column suspicious relationships (skip inverted dates already captured).
    if isinstance(relationships_report, dict) and "error" not in relationships_report:
        for item in relationships_report.get("findings") or []:
            cols = item.get("columns") or []
            if (
                item.get("finding_type") == "chronological_ordering_exception"
                and len(cols) == 2
                and frozenset(str(c) for c in cols) in inverted_date_pairs_reported
            ):
                continue
            primary_col = str(cols[0]) if cols else None
            rel_type = str(item.get("finding_type") or "cross_column_issue")
            _add_finding(
                dimension="consistency",
                severity="medium" if item.get("confidence") == "high" else "low",
                column=primary_col,
                issue=f"Cross-column {rel_type.replace('_', ' ')}: {', '.join(str(c) for c in cols)}",
                affected_rows_count=len(item.get("evidence") or []),
                sample_row_indices=[
                    int(e["row_index"])
                    for e in (item.get("evidence") or [])
                    if isinstance(e, dict) and "row_index" in e
                ],
                evidence=[],
                explanation=str(item.get("description") or ""),
                recommendation=f"Review the relationship between columns {cols} for data consistency.",
                source_tool="detect_suspicious_relationships",
            )

    # 5. Statistical anomaly findings (Plausibility dimension).
    if isinstance(anomaly_report, dict) and "error" not in anomaly_report:
        for col_res in anomaly_report.get("column_results") or []:
            if not col_res.get("anomalies_detected"):
                continue
            col = str(col_res["column"])
            methods_data = col_res.get("methods") or {}
            explanations = [
                str(m_info.get("explanation", ""))
                for m_info in methods_data.values()
                if m_info.get("outlier_count", 0) > 0
            ]
            sample_vals: list[Any] = []
            for m_info in methods_data.values():
                for s in (m_info.get("outliers_sample") or [])[:3]:
                    val = s.get("value")
                    if val is not None and val not in sample_vals:
                        sample_vals.append(val)

            _add_finding(
                dimension="plausibility",
                severity="medium",
                column=col,
                issue=f"Statistical outliers detected in '{col}'",
                affected_rows_count=int(col_res.get("affected_rows_count", 0)),
                sample_row_indices=col_res.get("affected_row_indices") or [],
                evidence=sample_vals,
                explanation=" ".join(explanations),
                recommendation=(
                    f"Verify extreme value(s) in '{col}' against domain expectations "
                    "to distinguish true anomalies from measurement or entry errors."
                ),
                source_tool="detect_anomalies_across_columns",
            )

        # 5b. Categorical typo and structural pattern anomalies (Consistency dimension).
        for cat_res in anomaly_report.get("categorical_results") or []:
            if not cat_res.get("anomalies_detected"):
                continue
            col = str(cat_res["column"])
            typos = cat_res.get("potential_typos") or []
            pattern_count = int(cat_res.get("pattern_outliers_count", 0))
            pattern_samples = cat_res.get("pattern_outliers_sample") or []

            if typos:
                evidence_vals = [str(t.get("value", "")) for t in typos[:5]]
                affected_cnt = sum(int(t.get("count", 1)) for t in typos)
                _add_finding(
                    dimension="consistency",
                    severity="medium",
                    column=col,
                    issue=f"Suspected categorical typos in '{col}'",
                    affected_rows_count=affected_cnt,
                    sample_row_indices=[],
                    evidence=evidence_vals,
                    explanation=str(cat_res.get("explanation") or ""),
                    recommendation=(
                        f"Verify rare label(s) in '{col}' against dominant categories "
                        "and standardize any unintended typos."
                    ),
                    source_tool="detect_categorical_and_pattern_anomalies",
                )
            elif pattern_count > 0:
                _add_finding(
                    dimension="consistency",
                    severity="medium",
                    column=col,
                    issue=f"Structural pattern anomalies in '{col}'",
                    affected_rows_count=pattern_count,
                    sample_row_indices=[
                        int(p["row_index"]) for p in pattern_samples if "row_index" in p
                    ],
                    evidence=[str(p.get("value", "")) for p in pattern_samples[:5]],
                    explanation=str(cat_res.get("explanation") or ""),
                    recommendation=(
                        f"Review values in '{col}' that deviate from the dominant format pattern."
                    ),
                    source_tool="detect_categorical_and_pattern_anomalies",
                )

    # Sort findings deterministically: severity first, then dimension, then column name.
    findings.sort(
        key=lambda f: (
            _SEVERITY_ORDER.get(f["severity"], 9),
            f["dimension"],
            f["column"] or "",
        )
    )
    for idx, finding in enumerate(findings, start=1):
        finding["id"] = f"F{idx}"

    findings_by_severity = {
        sev: sum(1 for f in findings if f["severity"] == sev)
        for sev in ("high", "medium", "low")
    }
    findings_by_dimension = {
        dim: sum(1 for f in findings if f["dimension"] == dim)
        for dim in _DIMENSIONS
    }
    affected_columns = sorted({str(f["column"]) for f in findings if f["column"] is not None})

    # Combine deduplicated recommendations from findings and suggest_cleaning_actions.
    recommendations = list(dict.fromkeys(
        [str(f["recommendation"]) for f in findings if f.get("recommendation")]
        + _mask_recommendation_examples(
            cleaning_report.get("suggestions") or [],
            pii_type_by_column,
            redact_pii,
        )
    ))

    if not findings:
        executive_summary = (
            f"No data quality, statistical anomaly, temporal, or PII issues were detected "
            f"in '{file_name}' ({overview['row_count']} rows, {overview['column_count']} columns)."
        )
    else:
        executive_summary = (
            f"Detected {len(findings)} finding(s) in '{file_name}' "
            f"({findings_by_severity['high']} high, {findings_by_severity['medium']} medium, "
            f"{findings_by_severity['low']} low) across {len(affected_columns)} column(s)."
        )

    return to_json_safe({
        "dataset": {
            "file_name": file_name,
            "row_count": overview["row_count"],
            "column_count": overview["column_count"],
            "missing_cells": overview["missing_cells"],
            "missing_percentage": overview["missing_percentage"],
            "duplicate_rows": overview["duplicate_rows"],
        },
        "summary": {
            "total_findings": len(findings),
            "findings_by_severity": findings_by_severity,
            "findings_by_dimension": findings_by_dimension,
            "affected_columns": affected_columns,
            "pii_detected": bool(pii_report.get("pii_detected", False)),
            "pii_redacted": redact_pii,
            "executive_summary": executive_summary,
        },
        "findings": findings,
        "recommendations": recommendations,
        "tools_executed": tools_executed,
        "generation_mode": "deterministic_local",
    })
