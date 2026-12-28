"""Shared, framework-independent Data Quality Core for RAISE.

Contains the pure read-only analytical tools and the CSV dataset loader
reused by both the FastAPI web backend and the standalone RAISE MCP server.
"""

from .loader import (
    SUPPORTED_EXTENSIONS,
    DatasetLoadError,
    DatasetTooLargeError,
    load_csv_stream,
    load_dataset_file,
)
from .reporting import (
    detect_anomalies_across_columns,
    generate_deterministic_quality_report,
)

__all__ = [
    "SUPPORTED_EXTENSIONS",
    "DatasetLoadError",
    "DatasetTooLargeError",
    "detect_anomalies_across_columns",
    "generate_deterministic_quality_report",
    "load_csv_stream",
    "load_dataset_file",
]
