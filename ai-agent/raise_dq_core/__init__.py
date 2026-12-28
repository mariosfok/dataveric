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

__all__ = [
    "SUPPORTED_EXTENSIONS",
    "DatasetLoadError",
    "DatasetTooLargeError",
    "load_csv_stream",
    "load_dataset_file",
]
