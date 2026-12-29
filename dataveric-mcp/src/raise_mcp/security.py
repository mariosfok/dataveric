"""Fail-closed path security checks for local dataset access."""

from __future__ import annotations

from pathlib import Path

from raise_dq_core.loader import SUPPORTED_EXTENSIONS, DatasetLoadError


class PathAccessError(PermissionError):
    """Raised when a requested dataset path violates local access restrictions."""


def _resolve_and_check_allowed(raw_path: str, allowed_dirs: tuple[Path, ...]) -> Path:
    """Resolve a path and enforce fail-closed allowlist, existence, and regular-file checks."""
    if not allowed_dirs:
        raise PathAccessError(
            "Access denied: no allowed directories are configured. "
            "Pass --allowed-dir <path> or set RAISE_MCP_ALLOWED_DIRS."
        )

    if not isinstance(raw_path, str) or not raw_path.strip():
        raise PathAccessError("File path must be a non-empty string.")
    if "\x00" in raw_path:
        raise PathAccessError("File path contains invalid null characters.")

    # Resolve symlinks and relative segments before any filesystem existence check.
    candidate = Path(raw_path.strip()).expanduser().resolve(strict=False)

    # Confirm the resolved target sits inside at least one authorized directory.
    is_allowed = any(candidate.is_relative_to(root.resolve()) for root in allowed_dirs)
    if not is_allowed:
        raise PathAccessError(
            "Access denied: path is outside allowed directories. "
            "Move the CSV into an allowed folder, or add its parent folder via "
            "--allowed-dir <folder> (or RAISE_MCP_ALLOWED_DIRS) in your MCP client config "
            "and refresh/restart the server."
        )

    if not candidate.exists():
        raise FileNotFoundError(f"File not found: {candidate.name}")

    if not candidate.is_file():
        raise PathAccessError("Target path must be a regular file, not a directory.")

    return candidate


def validate_dataset_path(raw_path: str, allowed_dirs: tuple[Path, ...]) -> Path:
    """Validate that `raw_path` points to a supported dataset file inside `allowed_dirs`."""
    candidate = _resolve_and_check_allowed(raw_path, allowed_dirs)
    if candidate.suffix.lower() not in SUPPORTED_EXTENSIONS:
        supported = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise DatasetLoadError(
            f"Unsupported file type '{candidate.suffix}'. Supported formats: {supported}."
        )
    return candidate


def validate_json_path(raw_path: str, allowed_dirs: tuple[Path, ...]) -> Path:
    """Validate that `raw_path` points to a `.json` schema or metadata file inside `allowed_dirs`."""
    candidate = _resolve_and_check_allowed(raw_path, allowed_dirs)
    if candidate.suffix.lower() != ".json":
        raise DatasetLoadError(
            f"Unsupported schema/metadata file type '{candidate.suffix}'. Expected a .json file."
        )
    return candidate
