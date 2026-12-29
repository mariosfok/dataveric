"""Configuration for the standalone DataVeric MCP Server."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ENV_ALLOWED_DIRS = "DATAVERIC_MCP_ALLOWED_DIRS"
ENV_MAX_FILE_MB = "DATAVERIC_MCP_MAX_FILE_MB"
# Legacy env var names kept as fallbacks so existing client configs continue to work.
LEGACY_ENV_ALLOWED_DIRS = "RAISE_MCP_ALLOWED_DIRS"
LEGACY_ENV_MAX_FILE_MB = "RAISE_MCP_MAX_FILE_MB"
DEFAULT_MAX_FILE_MB = 50.0
DEFAULT_CACHE_MAX_ITEMS = 4


@dataclass(frozen=True)
class McpServerConfig:
    """Immutable runtime settings for a DataVeric MCP server instance."""

    # Explicitly authorized local directories (fail-closed when empty).
    allowed_dirs: tuple[Path, ...]
    max_file_mb: float = DEFAULT_MAX_FILE_MB
    cache_max_items: int = DEFAULT_CACHE_MAX_ITEMS
    # Mask sensitive PII examples by default so raw values are not sent to external LLMs.
    redact_pii: bool = True


def build_config(
    *,
    allowed_dirs: list[str] | None = None,
    max_file_mb: float | None = None,
    cache_max_items: int = DEFAULT_CACHE_MAX_ITEMS,
    redact_pii: bool = True,
) -> McpServerConfig:
    """Combine CLI arguments and environment variables into a validated config."""
    raw_dirs: list[str] = []

    # Collect directories passed via --allowed-dir flags.
    if allowed_dirs:
        raw_dirs.extend(d for d in allowed_dirs if d and d.strip())

    # Append directories declared via DATAVERIC_MCP_ALLOWED_DIRS (or legacy RAISE_MCP_ALLOWED_DIRS).
    env_dirs = os.environ.get(ENV_ALLOWED_DIRS, "") or os.environ.get(LEGACY_ENV_ALLOWED_DIRS, "")
    if env_dirs.strip():
        raw_dirs.extend(d for d in env_dirs.split(os.pathsep) if d and d.strip())

    # Resolve and deduplicate directories while preserving order.
    resolved_dirs: list[Path] = []
    seen: set[Path] = set()
    for raw in raw_dirs:
        resolved = Path(raw.strip()).expanduser().resolve()
        if resolved not in seen:
            seen.add(resolved)
            resolved_dirs.append(resolved)

    # Determine max dataset size from CLI flag, environment variable, or default.
    effective_max_mb = max_file_mb
    if effective_max_mb is None:
        env_max = (
            os.environ.get(ENV_MAX_FILE_MB, "") or os.environ.get(LEGACY_ENV_MAX_FILE_MB, "")
        ).strip()
        effective_max_mb = float(env_max) if env_max else DEFAULT_MAX_FILE_MB
    if effective_max_mb <= 0:
        raise ValueError("max_file_mb must be a positive number.")

    return McpServerConfig(
        allowed_dirs=tuple(resolved_dirs),
        max_file_mb=effective_max_mb,
        cache_max_items=max(1, int(cache_max_items)),
        redact_pii=redact_pii,
    )
