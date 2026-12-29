"""Shared read-only dataset loading utilities for RAISE.

Reused by both FastAPI (streamed multipart uploads) and the local RAISE MCP
server (read-only local files). Designed so additional formats such as Excel
(`.xlsx`) can be registered in `_FILE_LOADERS` without duplicating tool logic.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import BinaryIO, Callable

import pandas as pd

# Supported local dataset file extensions.
SUPPORTED_EXTENSIONS: frozenset[str] = frozenset({".csv", ".xlsx"})


class DatasetLoadError(ValueError):
    """Raised when a dataset file or stream cannot be read or validated."""


class DatasetTooLargeError(DatasetLoadError):
    """Raised when a dataset exceeds the configured maximum file size."""


def load_csv_stream(
    stream: BinaryIO,
    *,
    max_bytes: int | None = None,
    max_mb_label: float | None = None,
) -> pd.DataFrame:
    """Read and validate a CSV binary stream into a string DataFrame with a 1-based index.

    Every cell is loaded as raw text (`dtype=str`, `keep_default_na=False`) so
    all analysis tools inspect the exact values written in the CSV file.
    """
    # Measure stream size without copying the whole file into a bytes object.
    stream.seek(0, io.SEEK_END)
    file_size = stream.tell()
    if file_size == 0:
        raise DatasetLoadError("CSV file is empty.")

    # Reject oversized files before pandas parses them into memory.
    if max_bytes is not None and file_size > max_bytes:
        limit_label = (
            max_mb_label if max_mb_label is not None else round(max_bytes / (1024 * 1024), 2)
        )
        raise DatasetTooLargeError(f"CSV file exceeds the {limit_label} MB limit.")

    # Parse only the header row with csv.reader so quoted headers containing
    # commas (e.g. '"Last, First",Age') are checked accurately for duplicates.
    stream.seek(0)
    first_line_bytes = stream.readline()
    first_line = first_line_bytes.decode("utf-8-sig", errors="replace")
    parsed_headers = next(csv.reader([first_line]), [])
    if not parsed_headers:
        raise DatasetLoadError("Dataset must contain columns.")

    normalized_headers = [header.strip() for header in parsed_headers]
    if len(set(normalized_headers)) != len(normalized_headers):
        raise DatasetLoadError("Dataset contains duplicate column names.")

    # Try UTF-8 (with optional BOM) first; fall back to latin-1 for legacy exports.
    stream.seek(0)
    try:
        df = pd.read_csv(
            stream,
            dtype=str,
            keep_default_na=False,
            encoding="utf-8-sig",
        )
    except UnicodeDecodeError:
        stream.seek(0)
        try:
            df = pd.read_csv(
                stream,
                dtype=str,
                keep_default_na=False,
                encoding="latin-1",
            )
        except Exception as error:
            raise DatasetLoadError(f"Could not parse CSV file: {error}") from error
    except Exception as error:
        raise DatasetLoadError(f"Could not parse CSV file: {error}") from error

    if df.columns.empty:
        raise DatasetLoadError("Dataset must contain columns.")

    # Use 1-based row numbers so row_index=1 always points to the first data row.
    df.index = pd.RangeIndex(start=1, stop=len(df) + 1)
    return df


def _load_csv_file(
    file_path: Path,
    *,
    max_bytes: int,
    max_file_mb: float,
) -> pd.DataFrame:
    # Open strictly read-only in binary mode so local datasets are never modified.
    with open(file_path, "rb") as handle:
        return load_csv_stream(handle, max_bytes=max_bytes, max_mb_label=max_file_mb)


def _load_excel_file(
    file_path: Path,
    *,
    max_bytes: int,
    max_file_mb: float,
) -> pd.DataFrame:
    """Read the first sheet of an Excel (.xlsx) workbook read-only as raw strings."""
    if file_path.stat().st_size == 0:
        raise DatasetLoadError("Excel file is empty.")

    # Lazy import so environments that only need CSV still work if openpyxl is absent.
    try:
        import openpyxl
    except ImportError as error:
        raise DatasetLoadError(
            "openpyxl is required to read Excel (.xlsx) files. "
            "Install with: pip install openpyxl"
        ) from error

    # Inspect only the header row first in read-only mode to catch duplicate headers
    # before pandas auto-renames them (e.g. 'age' -> 'age.1').
    wb = None
    try:
        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        if not wb.sheetnames:
            raise DatasetLoadError("Excel workbook contains no sheets.")
        sheet = wb[wb.sheetnames[0]]
        first_row = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), None)
    except DatasetLoadError:
        raise
    except Exception as error:
        raise DatasetLoadError(f"Could not read Excel file: {error}") from error
    finally:
        if wb is not None:
            wb.close()

    if not first_row or all(cell is None or str(cell).strip() == "" for cell in first_row):
        raise DatasetLoadError("Excel sheet is empty or has no header row.")

    # Trim trailing empty cells beyond the last non-empty header column.
    headers = [str(cell).strip() if cell is not None else "" for cell in first_row]
    while headers and headers[-1] == "":
        headers.pop()
    if not headers:
        raise DatasetLoadError("Dataset must contain columns.")
    if len(set(headers)) != len(headers):
        raise DatasetLoadError("Dataset contains duplicate column names.")

    try:
        df = pd.read_excel(
            file_path,
            sheet_name=0,
            dtype=str,
            keep_default_na=False,
            engine="openpyxl",
        )
    except Exception as error:
        raise DatasetLoadError(f"Could not parse Excel file: {error}") from error

    if df.columns.empty:
        raise DatasetLoadError("Dataset must contain columns.")

    # Keep column names as plain strings and assign 1-based row numbers.
    df.columns = [str(col) for col in df.columns]
    df.index = pd.RangeIndex(start=1, stop=len(df) + 1)
    return df


# Registry mapping lowercase file suffixes to their loader functions.
_FILE_LOADERS: dict[str, Callable[..., pd.DataFrame]] = {
    ".csv": _load_csv_file,
    ".xlsx": _load_excel_file,
}


def load_dataset_file(
    path: str | Path,
    *,
    max_file_mb: float = 50.0,
) -> pd.DataFrame:
    """Load a local dataset file read-only after validating extension and file size."""
    file_path = Path(path)
    suffix = file_path.suffix.lower()

    loader = _FILE_LOADERS.get(suffix)
    if loader is None:
        supported = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise DatasetLoadError(
            f"Unsupported file format '{suffix}'. Currently supported: {supported}."
        )

    # Check the file size on disk before opening and parsing it into RAM.
    max_bytes = int(max_file_mb * 1024 * 1024)
    file_size = file_path.stat().st_size
    if file_size > max_bytes:
        raise DatasetTooLargeError(f"Dataset file exceeds the {max_file_mb} MB limit.")

    return loader(file_path, max_bytes=max_bytes, max_file_mb=max_file_mb)
