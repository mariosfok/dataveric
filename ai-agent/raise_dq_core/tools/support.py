from __future__ import annotations

from typing import Any

import pandas as pd

from .core import (
    extract_clean_series,
    infer_column_type,
    parse_datetime,
    to_json_safe,
    validate_column,
    validate_columns,
    validate_dataframe,
)


def compare_columns(df: pd.DataFrame, column_a: str, column_b: str, limit: int = 15) -> dict[str, Any]:
    """
    Compare two columns across schema/types, missingness overlap, value set overlap,
    and statistical/ordering relationships.
    """
    err = validate_dataframe(df)
    if err:
        return {"error": err}
    for col in (column_a, column_b):
        col_err = validate_column(df, col)
        if col_err:
            return {"error": col_err}

    safe_limit = max(1, min(int(limit), 30))
    clean_a, non_empty_a, _ = extract_clean_series(df[column_a])
    clean_b, non_empty_b, _ = extract_clean_series(df[column_b])

    meta_a = infer_column_type(df[column_a])
    meta_b = infer_column_type(df[column_b])

    na_a = clean_a.isna()
    na_b = clean_b.isna()

    both_present = int((~na_a & ~na_b).sum())
    both_missing = int((na_a & na_b).sum())
    only_a_missing = int((na_a & ~na_b).sum())
    only_b_missing = int((~na_a & na_b).sum())

    set_a = set(non_empty_a.unique().tolist())
    set_b = set(non_empty_b.unique().tolist())
    intersection = set_a & set_b
    union = set_a | set_b
    jaccard = round(len(intersection) / len(union), 4) if union else 0.0

    both_mask = ~na_a & ~na_b
    exact_matches = int((clean_a[both_mask] == clean_b[both_mask]).sum()) if both_present > 0 else 0

    comparison: dict[str, Any] = {
        "column_a": {
            "name": column_a,
            "inferred_type": meta_a["inferred_type"],
            "distinct_count": meta_a["distinct_count"],
            "missing_count": meta_a["missing_count"],
        },
        "column_b": {
            "name": column_b,
            "inferred_type": meta_b["inferred_type"],
            "distinct_count": meta_b["distinct_count"],
            "missing_count": meta_b["missing_count"],
        },
        "alignment": {
            "both_present_rows": both_present,
            "both_missing_rows": both_missing,
            "missing_only_in_a": only_a_missing,
            "missing_only_in_b": only_b_missing,
            "exact_value_match_rows": exact_matches,
            "exact_match_percentage": round((exact_matches / both_present) * 100, 2) if both_present else 0.0,
            "shared_distinct_values_count": len(intersection),
            "jaccard_similarity": jaccard,
        },
    }

    num_a = pd.to_numeric(clean_a, errors="coerce").astype("float64")
    num_b = pd.to_numeric(clean_b, errors="coerce").astype("float64")
    paired_num = pd.DataFrame({"a": num_a, "b": num_b}).dropna()

    if len(paired_num) >= 2:
        diff = paired_num["a"] - paired_num["b"]
        corr_val = (
            float(paired_num["a"].corr(paired_num["b"]))
            if paired_num["a"].std() > 0 and paired_num["b"].std() > 0
            else None
        )
        a_gt_b = int((paired_num["a"] > paired_num["b"]).sum())
        a_lt_b = int((paired_num["a"] < paired_num["b"]).sum())
        a_eq_b = int((paired_num["a"] == paired_num["b"]).sum())

        comparison["numeric_comparison"] = {
            "paired_numeric_rows": len(paired_num),
            "pearson_correlation": round(corr_val, 4) if corr_val is not None else None,
            "difference_a_minus_b": {
                "mean": float(diff.mean()),
                "median": float(diff.median()),
                "min": float(diff.min()),
                "max": float(diff.max()),
            },
            "ordering_counts": {
                "a_greater_than_b": a_gt_b,
                "a_equal_to_b": a_eq_b,
                "a_less_than_b": a_lt_b,
            },
        }

    if meta_a["inferred_type"] == "datetime" and meta_b["inferred_type"] == "datetime":
        dt_a = parse_datetime(clean_a.dropna()).reindex(df.index)
        dt_b = parse_datetime(clean_b.dropna()).reindex(df.index)
        paired_dt = pd.DataFrame({"a": dt_a, "b": dt_b}).dropna()
        if not paired_dt.empty:
            a_after_b = paired_dt[paired_dt["a"] > paired_dt["b"]]
            comparison["datetime_comparison"] = {
                "paired_datetime_rows": len(paired_dt),
                "a_after_b_count": int(len(a_after_b)),
                "a_before_or_equal_b_count": int((paired_dt["a"] <= paired_dt["b"]).sum()),
                "sample_a_after_b_indices": [int(i) for i in a_after_b.index.tolist()[:safe_limit]],
            }

    return to_json_safe(comparison)


def detect_suspicious_relationships(df: pd.DataFrame, limit: int = 15) -> dict[str, Any]:
    """
    Scan column pairs to uncover suspicious cross-column relationships, logical ordering
    violations, functional dependency exceptions, redundant columns, and co-missingness,
    returning structured findings with concrete evidence and confidence levels.
    """
    err = validate_dataframe(df)
    if err:
        return {"error": err}

    if len(df.columns) < 2:
        return {"error": "At least two columns are required to analyze cross-column relationships."}

    safe_limit = max(1, min(int(limit), 30))
    cols = [str(c) for c in df.columns[:30]]
    findings: list[dict[str, Any]] = []

    cleaned_map: dict[str, pd.Series] = {}
    meta_map: dict[str, dict[str, Any]] = {}
    num_map: dict[str, pd.Series] = {}
    dt_map: dict[str, pd.Series] = {}

    for col in cols:
        c_s, non_empty, _ = extract_clean_series(df[col])
        cleaned_map[col] = c_s
        meta = infer_column_type(df[col])
        meta_map[col] = meta
        if meta["inferred_type"] == "numeric":
            num_map[col] = pd.to_numeric(c_s, errors="coerce").astype("float64")
        elif meta["inferred_type"] == "datetime":
            dt_map[col] = parse_datetime(non_empty).reindex(df.index)

    for i in range(len(cols)):
        for j in range(i + 1, len(cols)):
            col_a = cols[i]
            col_b = cols[j]
            ca = cleaned_map[col_a]
            cb = cleaned_map[col_b]

            if col_a in num_map and col_b in num_map:
                paired = pd.DataFrame({"a": num_map[col_a], "b": num_map[col_b]}).dropna()
                n_p = len(paired)
                if n_p >= 10:
                    a_le_b_ratio = float((paired["a"] <= paired["b"]).mean())
                    b_le_a_ratio = float((paired["b"] <= paired["a"]).mean())

                    if 0.90 <= a_le_b_ratio < 1.0:
                        viol = paired[paired["a"] > paired["b"]]
                        findings.append({
                            "finding_type": "numeric_ordering_exception",
                            "columns": [col_a, col_b],
                            "confidence": "high" if a_le_b_ratio >= 0.95 and n_p >= 20 else "medium",
                            "description": (
                                f"'{col_a}' is <= '{col_b}' in {round(a_le_b_ratio * 100, 1)}% of rows, "
                                f"but {len(viol)} row(s) violate this relationship."
                            ),
                            "evidence": [
                                {"row_index": int(idx), col_a: float(r["a"]), col_b: float(r["b"])}
                                for idx, r in viol.head(5).iterrows()
                            ],
                        })
                    elif 0.90 <= b_le_a_ratio < 1.0:
                        viol = paired[paired["b"] > paired["a"]]
                        findings.append({
                            "finding_type": "numeric_ordering_exception",
                            "columns": [col_a, col_b],
                            "confidence": "high" if b_le_a_ratio >= 0.95 and n_p >= 20 else "medium",
                            "description": (
                                f"'{col_b}' is <= '{col_a}' in {round(b_le_a_ratio * 100, 1)}% of rows, "
                                f"but {len(viol)} row(s) violate this relationship."
                            ),
                            "evidence": [
                                {"row_index": int(idx), col_a: float(r["a"]), col_b: float(r["b"])}
                                for idx, r in viol.head(5).iterrows()
                            ],
                        })

                    if paired["a"].std() > 0 and paired["b"].std() > 0:
                        r_val = float(paired["a"].corr(paired["b"]))
                        if abs(r_val) >= 0.995:
                            findings.append({
                                "finding_type": "near_redundant_numeric_columns",
                                "columns": [col_a, col_b],
                                "confidence": "high",
                                "description": (
                                    f"'{col_a}' and '{col_b}' exhibit near-perfect linear correlation "
                                    f"(r = {round(r_val, 4)}), suggesting derived or redundant data."
                                ),
                                "evidence": [
                                    {"row_index": int(idx), col_a: float(r["a"]), col_b: float(r["b"])}
                                    for idx, r in paired.head(3).iterrows()
                                ],
                            })

            if col_a in dt_map and col_b in dt_map:
                paired_dt = pd.DataFrame({"a": dt_map[col_a], "b": dt_map[col_b]}).dropna()
                n_dt = len(paired_dt)
                if n_dt >= 5:
                    a_le_b = float((paired_dt["a"] <= paired_dt["b"]).mean())
                    b_le_a = float((paired_dt["b"] <= paired_dt["a"]).mean())
                    if 0.85 <= a_le_b < 1.0:
                        viol = paired_dt[paired_dt["a"] > paired_dt["b"]]
                        findings.append({
                            "finding_type": "chronological_ordering_exception",
                            "columns": [col_a, col_b],
                            "confidence": "high" if a_le_b >= 0.95 else "medium",
                            "description": (
                                f"'{col_a}' precedes or equals '{col_b}' in {round(a_le_b * 100, 1)}% of rows, "
                                f"with {len(viol)} chronological inversion(s)."
                            ),
                            "evidence": [
                                {"row_index": int(idx), col_a: str(ca.loc[idx]), col_b: str(cb.loc[idx])}
                                for idx in viol.index[:5]
                            ],
                        })
                    elif 0.85 <= b_le_a < 1.0:
                        viol = paired_dt[paired_dt["b"] > paired_dt["a"]]
                        findings.append({
                            "finding_type": "chronological_ordering_exception",
                            "columns": [col_a, col_b],
                            "confidence": "high" if b_le_a >= 0.95 else "medium",
                            "description": (
                                f"'{col_b}' precedes or equals '{col_a}' in {round(b_le_a * 100, 1)}% of rows, "
                                f"with {len(viol)} chronological inversion(s)."
                            ),
                            "evidence": [
                                {"row_index": int(idx), col_a: str(ca.loc[idx]), col_b: str(cb.loc[idx])}
                                for idx in viol.index[:5]
                            ],
                        })

            paired_cat = pd.DataFrame({"a": ca, "b": cb}).dropna()
            if len(paired_cat) >= 15:
                for key_col, val_col in (("a", "b"), ("b", "a")):
                    key_name = col_a if key_col == "a" else col_b
                    val_name = col_b if val_col == "b" else col_a
                    n_keys = paired_cat[key_col].nunique()
                    n_vals = paired_cat[val_col].nunique()
                    if 2 <= n_keys <= 100 and n_vals >= 2 and n_keys < len(paired_cat) * 0.7:
                        per_key_nunique = paired_cat.groupby(key_col)[val_col].nunique()
                        consistent_keys_ratio = float((per_key_nunique == 1).mean())
                        violating_keys = per_key_nunique[per_key_nunique > 1].index.tolist()
                        if 0.85 <= consistent_keys_ratio < 1.0 and 1 <= len(violating_keys) <= 5:
                            sample_key = violating_keys[0]
                            sample_rows = paired_cat[paired_cat[key_col] == sample_key]
                            findings.append({
                                "finding_type": "functional_dependency_exception",
                                "columns": [key_name, val_name],
                                "confidence": "medium",
                                "description": (
                                    f"'{key_name}' deterministically maps to a single '{val_name}' in "
                                    f"{round(consistent_keys_ratio * 100, 1)}% of keys, but {len(violating_keys)} "
                                    f"key(s) have conflicting '{val_name}' values."
                                ),
                                "evidence": [
                                    {"row_index": int(idx), key_name: str(r[key_col]), val_name: str(r[val_col])}
                                    for idx, r in sample_rows.head(5).iterrows()
                                ],
                            })

            na_a = ca.isna()
            na_b = cb.isna()
            missing_a_cnt = int(na_a.sum())
            if missing_a_cnt >= 3 and (na_a == na_b).all():
                findings.append({
                    "finding_type": "identical_missingness_pattern",
                    "columns": [col_a, col_b],
                    "confidence": "high",
                    "description": (
                        f"'{col_a}' and '{col_b}' are missing in the exact same {missing_a_cnt} row(s), "
                        "indicating block-level missing records."
                    ),
                    "evidence": [int(idx) for idx in df.index[na_a].tolist()[:10]],
                })

    return to_json_safe({
        "analyzed_columns_count": len(cols),
        "findings_count": len(findings),
        "findings": findings[:safe_limit],
    })


SUPPORTED_QUERY_CONDITIONS = frozenset({
    "is_missing",
    "not_missing",
    "equals",
    "not_equals",
    "contains",
    "greater_than",
    "less_than",
    "is_non_numeric",
})


def _build_filter_mask(
    df: pd.DataFrame,
    column: str,
    condition: str,
    value: str | float | None = None,
) -> tuple[pd.Series | None, str | None]:
    """Validate a filter condition and return a boolean row mask aligned with `df.index`."""
    col_err = validate_column(df, column)
    if col_err:
        return None, col_err

    cond = str(condition).lower().strip()
    if cond not in SUPPORTED_QUERY_CONDITIONS:
        return None, (
            f"Unsupported condition '{condition}'. "
            f"Supported: {sorted(SUPPORTED_QUERY_CONDITIONS)}"
        )

    cleaned, _, _ = extract_clean_series(df[column])

    if cond == "is_missing":
        return cleaned.isna(), None
    if cond == "not_missing":
        return cleaned.notna(), None
    if cond == "is_non_numeric":
        num_s = pd.to_numeric(cleaned, errors="coerce").astype("float64")
        return cleaned.notna() & num_s.isna(), None

    if cond in {"equals", "not_equals", "contains"}:
        if value is None:
            return None, f"Parameter 'value' is required for condition '{cond}'."
        target_str = str(value).strip().lower()
        lowered = cleaned.str.lower()
        if cond == "equals":
            return lowered.fillna("") == target_str, None
        if cond == "not_equals":
            return cleaned.notna() & (lowered != target_str), None
        return lowered.str.contains(target_str, regex=False, na=False), None

    # Numeric comparison conditions: greater_than / less_than.
    if value is None:
        return None, f"Parameter 'value' is required for condition '{cond}'."
    try:
        threshold = float(value)
    except (TypeError, ValueError):
        return None, f"Parameter 'value' must be numeric for condition '{cond}'."
    num_s = pd.to_numeric(cleaned, errors="coerce").astype("float64")
    mask = (num_s > threshold) if cond == "greater_than" else (num_s < threshold)
    return mask, None


def _truncate_cell(value: Any, max_chars: int) -> Any:
    """Truncate overly long string values so row previews stay compact."""
    if isinstance(value, str) and len(value) > max_chars:
        return value[:max_chars] + "... [truncated]"
    return value


def query_rows(
    df: pd.DataFrame,
    column: str,
    condition: str,
    value: str | float | None = None,
    limit: int = 15,
) -> dict[str, Any]:
    """
    Safely filter and inspect rows matching a deterministic condition on a column
    to gather concrete row-level evidence.
    """
    err = validate_dataframe(df)
    if err:
        return {"error": err}

    mask, mask_err = _build_filter_mask(df, column, condition, value)
    if mask_err or mask is None:
        return {"error": mask_err}

    cond = str(condition).lower().strip()
    safe_limit = max(1, min(int(limit), 30))
    matched = df[mask]
    display_cols = list(df.columns[:15])
    sample_records = []
    for idx, row in matched[display_cols].head(safe_limit).iterrows():
        sample_records.append({
            "row_index": int(idx),
            "data": row.to_dict(),
        })

    return to_json_safe({
        "column": column,
        "condition": cond,
        "filter_value": value,
        "matching_rows_count": int(len(matched)),
        "total_rows": len(df),
        "sample_rows": sample_records,
    })


def query_dataset_rows(
    df: pd.DataFrame,
    *,
    columns: list[str] | None = None,
    filter_column: str | None = None,
    condition: str | None = None,
    value: str | float | None = None,
    offset: int = 0,
    limit: int = 20,
    max_cell_chars: int = 200,
) -> dict[str, Any]:
    """Return a paginated, optionally filtered slice of rows without dumping the whole dataset."""
    err = validate_dataframe(df)
    if err:
        return {"error": err}

    # Cap default column selection so wide tables do not overwhelm LLM context windows.
    selected_cols, col_err = validate_columns(df, columns, max_columns=25)
    if col_err:
        return {"error": col_err}

    has_filter_col = filter_column is not None and str(filter_column).strip() != ""
    has_condition = condition is not None and str(condition).strip() != ""
    if has_filter_col != has_condition:
        return {
            "error": "Both 'filter_column' and 'condition' must be provided together when filtering."
        }

    filter_info: dict[str, Any] | None = None
    if has_filter_col and has_condition:
        assert filter_column is not None and condition is not None
        mask, mask_err = _build_filter_mask(df, filter_column, condition, value)
        if mask_err or mask is None:
            return {"error": mask_err}
        matched = df[mask]
        filter_info = {
            "column": filter_column,
            "condition": str(condition).lower().strip(),
            "value": value,
        }
    else:
        matched = df

    # Clamp pagination values so callers can never request an unbounded slice.
    safe_offset = max(0, int(offset))
    safe_limit = max(1, min(int(limit), 50))
    safe_max_cell = max(20, int(max_cell_chars))
    matching_count = int(len(matched))

    page_df = matched[selected_cols].iloc[safe_offset : safe_offset + safe_limit]
    rows: list[dict[str, Any]] = []
    for idx, row in page_df.iterrows():
        rows.append({
            "row_index": int(idx),
            "data": {
                col: _truncate_cell(val, safe_max_cell)
                for col, val in row.to_dict().items()
            },
        })

    has_more = (safe_offset + len(rows)) < matching_count
    return to_json_safe({
        "total_rows": len(df),
        "matching_rows_count": matching_count,
        "offset": safe_offset,
        "limit": safe_limit,
        "returned_rows_count": len(rows),
        "has_more": has_more,
        "next_offset": (safe_offset + len(rows)) if has_more else None,
        "selected_columns": selected_cols,
        "total_dataset_columns": len(df.columns),
        "columns_truncated": bool(columns is None and len(df.columns) > len(selected_cols)),
        "filter": filter_info,
        "rows": rows,
    })
