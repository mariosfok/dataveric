# RAISE MCP Server (`raise-mcp`)

A standalone, **local-first** Model Context Protocol (MCP) server that exposes **RAISE AI Data Quality** analytical tools directly to AI clients such as **Cursor**, **Claude Desktop**, and **VS Code**.

- **100% local processing:** reads CSV datasets directly from your computer using `pandas` and the shared `raise_dq_core` library.
- **No cloud or web stack required:** does not need Spring Boot, PostgreSQL, Docker, FastAPI, or external LLM API keys.
- **Privacy & security by default:** fail-closed directory allowlist (`--allowed-dir`), path traversal protection, read-only access, file size limits, paginated row querying, and automatic PII masking.

## Installation (Local Development)

From the repository root:

```powershell
# Using pip
pip install -e .

# Or using uv (recommended if using an existing venv)
uv pip install -e .
```

Optional extras:

```powershell
pip install -e ".[excel]"   # Prepare openpyxl for future .xlsx support
pip install -e ".[ml]"      # Add scikit-learn for Isolation Forest support
pip install -e ".[dev]"     # Add pytest for local testing
```

> **Note:** `raise-mcp` is not yet published to PyPI. Once published, installation will be `pip install raise-mcp`.

## Quick Configuration

### Cursor (`.cursor/mcp.json` or `~/.cursor/mcp.json`)

```json
{
  "mcpServers": {
    "raise-data-quality": {
      "command": "raise-mcp",
      "args": ["--allowed-dir", "C:/Users/YourName/Documents/datasets"]
    }
  }
}
```

### Claude Desktop (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "raise-data-quality": {
      "command": "raise-mcp",
      "args": ["--allowed-dir", "C:/Users/YourName/Documents/datasets"]
    }
  }
}
```

See ready-to-copy templates in `raise-mcp/examples/` and the full guide in [`docs/MCP_GUIDE.md`](../docs/MCP_GUIDE.md).

## Available Tools

| Tool | Purpose |
| :--- | :--- |
| `profile_dataset` | Dataset dimensions, inferred column types, missing counts, stats, and distributions (PII masked). |
| `assess_data_quality` | Deterministic checks for Completeness, Uniqueness, Validity, Consistency, and Temporal consistency. |
| `detect_anomalies` | IQR and Modified Z-score (MAD) outlier detection across numeric columns with statistical explanations. |
| `detect_pii` | Detects emails, phone numbers, IBANs, IPv4 addresses, and identifier column names with masked examples. |
| `query_dataset` | Safe paginated and filtered row/column inspection (hard cap: 50 rows per call, PII masked). |
| `generate_quality_report` | Comprehensive local JSON report with findings, severity, affected columns/rows, and recommendations. |

## CLI Check

```powershell
raise-mcp --version
```
