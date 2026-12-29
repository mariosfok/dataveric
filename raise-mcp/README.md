# RAISE MCP Server (`raise-mcp`)

A standalone, **local-first** Model Context Protocol (MCP) server that exposes **RAISE AI Data Quality** analytical tools directly to AI clients such as **Cursor**, **Claude Desktop**, **VS Code**, and **Antigravity**.

> **Disclaimer:** Independent academic B.Sc. thesis project (University of Macedonia), inspired by the RAISE Suite ecosystem. Not an official package of, nor affiliated with or endorsed by, the RAISE / RAISE Suite consortium or the European Union.

- **100% local processing:** reads CSV and Excel (`.xlsx`) datasets directly from your computer using `pandas` and the shared `raise_dq_core` library.
- **No cloud or web stack required:** does not need Spring Boot, PostgreSQL, Docker, FastAPI, or external LLM API keys.
- **Privacy & security by default:** fail-closed directory allowlist (`--allowed-dir`), path traversal protection, read-only access, file size limits, paginated row querying, and automatic PII masking.

## Quick Start (Zero-Install via `uvx` — Recommended)

No manual install needed! Add this to your MCP client config (for example **Cursor**, **Claude Desktop**, or **Antigravity**):

```json
{
  "mcpServers": {
    "raise-data-quality": {
      "command": "uvx",
      "args": [
        "raise-mcp",
        "--allowed-dir",
        "C:/Users/YourName/Documents/datasets"
      ]
    }
  }
}
```

## Standard Installation (`pip`)

```bash
pip install raise-mcp
raise-mcp --version
```

Optional extras:

```bash
pip install "raise-mcp[excel]"   # Prepare openpyxl for future .xlsx support
pip install "raise-mcp[ml]"      # Add scikit-learn for Isolation Forest support
```

Then set `"command": "raise-mcp"` and `"args": ["--allowed-dir", "C:/Users/YourName/Documents/datasets"]` in your MCP client config.

## Authorizing Dataset Folders (`--allowed-dir`)

For security, `raise-mcp` can **only** read CSV files inside folders explicitly listed via `--allowed-dir` (or the `RAISE_MCP_ALLOWED_DIRS` environment variable). If you keep datasets in more than one folder, repeat `--allowed-dir`:

```json
"args": [
  "raise-mcp",
  "--allowed-dir", "C:/Users/YourName/Documents/datasets",
  "--allowed-dir", "C:/Users/YourName/Desktop"
]
```

> If a requested CSV is outside your allowed folders, `raise-mcp` returns an actionable `access_denied` error telling you which flag to add.

## Available Tools (v0.2.1)

| Tool | Purpose |
| :--- | :--- |
| `profile_dataset` | Dataset dimensions, inferred column types, missing counts, stats, and distributions (PII masked). |
| `assess_data_quality` | Deterministic checks for Completeness, Uniqueness, Validity, Consistency, and Temporal consistency. |
| `detect_anomalies` | IQR and Modified Z-score (MAD) numeric outliers plus categorical typos and pattern anomalies. |
| `detect_pii` | Detects emails, phone numbers, IBANs, IPv4 addresses, and identifier column names with masked examples. |
| `validate_schema` | Validates against RDA/RAISE maDMP, JSON Schema, or Frictionless specs, checks FAIR metadata, and flags GDPR conflicts. |
| `preview_cleaning` | Non-destructive before/after simulation of cleaning transformations (original file never modified). |
| `query_dataset` | Safe paginated and filtered row/column inspection (hard cap: 50 rows per call, PII masked). |
| `generate_quality_report` | Comprehensive local JSON report with findings, severity, affected columns/rows, and recommendations. |

## Local Development

From the repository root:

```bash
pip install -e ".[dev]"
pytest raise-mcp/tests -v
```

See ready-to-copy client templates in `raise-mcp/examples/` and the full guide on GitHub: [`docs/MCP_GUIDE.md`](https://github.com/mariosfok/raise-ai-data-quality/blob/main/docs/MCP_GUIDE.md).
