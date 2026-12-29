"""Pytest path configuration for running RAISE MCP tests before packaging (Phase 4)."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
AI_AGENT_DIR = REPO_ROOT / "ai-agent"
MCP_SRC_DIR = REPO_ROOT / "dataveric-mcp" / "src"

for path in (AI_AGENT_DIR, MCP_SRC_DIR):
    path_str = str(path)
    if path_str not in sys.path:
        sys.path.insert(0, path_str)
