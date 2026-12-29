# RAISE MCP Server Guide

Use **RAISE AI Data Quality** tools directly inside **Cursor**, **Claude Desktop**, or **VS Code** — completely locally, without uploading datasets to the cloud or running the web application stack.

> **Disclaimer:** Independent academic B.Sc. thesis project (University of Macedonia), inspired by the RAISE Suite ecosystem. Not an official package of, nor affiliated with or endorsed by, the RAISE / RAISE Suite consortium or the European Union.

---

## 1. What Is MCP?

The **Model Context Protocol (MCP)** is an open standard that lets AI assistants connect to trusted, external tools on your computer. Think of it as **"USB-C for AI tools"**:

- Without MCP, asking an AI assistant to inspect a dataset means either uploading the raw CSV to a cloud chat window (risky for sensitive research data and impractical for large files) or letting the model write ad-hoc code from scratch.
- With MCP, your AI client automatically starts a lightweight local tool server (`raise-mcp`) over **STDIO** (`stdin`/`stdout`), calls verified local `pandas` algorithms directly on your machine, and receives only compact, structured JSON results.

---

## 2. What RAISE MCP Does

`raise-mcp` exposes the core deterministic data quality engine of this project (`raise_dq_core`) as **8 read-only MCP tools** supporting both **CSV** and **Excel (`.xlsx`)**:

```text
Cursor / Claude Desktop / VS Code (MCP Client)
              │
              │  JSON-RPC over STDIO (logs -> stderr)
              ▼
         raise-mcp  (local Python CLI, started automatically by client)
              │
              ├── Path Security Guard (--allowed-dir allowlist, anti-traversal)
              ├── Read-Only Local CSV Loader & LRU Cache
              ▼
       raise_dq_core  (shared with the RAISE FastAPI backend)
```

Key properties:

- **Zero web-stack dependencies:** does not require Spring Boot, PostgreSQL, Neon, Render, Docker, React, FastAPI, or LM Studio.
- **No duplicate logic:** reuses the exact same Python analysis modules (`ai-agent/raise_dq_core/`) as the web application.
- **Privacy by default:** files stay on your computer, raw datasets are never uploaded, and potential PII values (emails, phone numbers, IBANs, IPv4 addresses, personal identifiers) are automatically masked before results are returned to the AI client.

---

## 3. Requirements

- **Python 3.10+** (tested on Python 3.12)
- An MCP-compatible AI client:
  - **Cursor**
  - **Claude Desktop**
  - **VS Code** (with MCP support enabled)
- **Supported dataset formats:** `.csv` (UTF-8, UTF-8 with BOM, or Latin-1) and **`.xlsx` (Excel)**.

---

## 4. Installation

### Option 1: Zero-Install via `uvx` (Recommended)

`raise-mcp` is published on [PyPI](https://pypi.org/project/raise-mcp/). If you have [`uv`](https://docs.astral.sh/uv/) installed, no manual installation is needed — configure your client to run `uvx raise-mcp` directly (see Section 5), or test it in your terminal:

```powershell
uvx raise-mcp --version
# Expected output: raise-mcp 0.2.0
```

### Option 2: Standard Install via `pip`

```powershell
pip install raise-mcp
raise-mcp --version
# Expected output: raise-mcp 0.2.0
```

Optional extras:

```powershell
pip install "raise-mcp[ml]"   # Adds scikit-learn for multivariate ML checks
```

### Option 3: Local Development Install (from Repository)

```powershell
git clone https://github.com/mariosfok/raise-ai-data-quality.git
cd raise-ai-data-quality
pip install -e ".[dev]"
```

---

## 5. Client Configuration

Before connecting, choose one or more folders where your research CSV files live (for example `C:/Users/YourName/Documents/datasets`). `raise-mcp` **denies all file access** unless at least one directory is explicitly authorized via `--allowed-dir` or `RAISE_MCP_ALLOWED_DIRS`.

Ready-to-copy templates are also available under [`raise-mcp/examples/`](../raise-mcp/examples/).

### A. Cursor

Add the server to `.cursor/mcp.json` (project-level) or `~/.cursor/mcp.json` (global):

```json
{
  "mcpServers": {
    "raise-data-quality": {
      "command": "raise-mcp",
      "args": [
        "--allowed-dir",
        "C:/Users/YourName/Documents/datasets"
      ],
      "env": {
        "RAISE_MCP_MAX_FILE_MB": "50"
      }
    }
  }
}
```

Restart Cursor (or refresh MCP servers in **Settings → MCP**).

### B. Claude Desktop

Open your Claude Desktop configuration file:

- **Windows:** `%APPDATA%\Claude\claude_desktop_config.json`
- **macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`

Add:

```json
{
  "mcpServers": {
    "raise-data-quality": {
      "command": "raise-mcp",
      "args": [
        "--allowed-dir",
        "C:/Users/YourName/Documents/datasets"
      ],
      "env": {
        "RAISE_MCP_MAX_FILE_MB": "50"
      }
    }
  }
}
```

Fully quit and reopen Claude Desktop.

### C. VS Code

Create `.vscode/mcp.json` in your workspace:

```json
{
  "servers": {
    "raise-data-quality": {
      "type": "stdio",
      "command": "raise-mcp",
      "args": [
        "--allowed-dir",
        "C:/Users/YourName/Documents/datasets"
      ],
      "env": {
        "RAISE_MCP_MAX_FILE_MB": "50"
      }
    }
  }
}
```

### Multiple Allowed Directories

Repeat `--allowed-dir` as many times as needed:

```json
"args": [
  "--allowed-dir", "C:/Users/YourName/Documents/datasets",
  "--allowed-dir", "D:/Research/clinical_csvs"
]
```

Alternatively, set the environment variable `RAISE_MCP_ALLOWED_DIRS` separated by `;` (Windows) or `:` (macOS/Linux).

> **Tip for virtual environments (Windows):** If `raise-mcp` is not on your global `PATH`, set `"command"` to the full path of the script inside your virtual environment (for example `"C:/path/to/raise-ai-data-quality/ai-agent/.venv/Scripts/raise-mcp.exe"`).

---

## 6. Example Prompts

Once configured, you can ask your AI assistant questions like:

- **Comprehensive audit:**
  > *"Analyze `C:/Users/YourName/Documents/datasets/research_dataset.csv` using RAISE. Identify data quality issues, detect anomalies, check for PII, and generate a comprehensive report."*
- **Quick profile:**
  > *"Profile `research_dataset.csv` with RAISE and summarize column types, missing values, and basic statistics."*
- **Anomaly detection:**
  > *"Run IQR and Modified Z-score anomaly detection on `SepalWidthCm` and `PetalLengthCm` in `01_iris_semantic.csv`, and explain why each row was flagged."*
- **PII / GDPR check:**
  > *"Check `03_hr_privacy_dups.csv` for any personally identifiable information before I share it publicly."*
- **Safe row inspection:**
  > *"Show me the first 10 rows of `02_clinical_patients.csv` where `blood_pressure` is non-numeric."*

---

## 7. Available MCP Tools (v0.2.0)

| Tool | Parameters | Description |
| :--- | :--- | :--- |
| **`profile_dataset`** | `file_path`, `columns?` | Dataset dimensions, inferred column types, missing counts, duplicates, numeric/datetime summaries, and top values. Sample values in PII-flagged columns are automatically masked. |
| **`assess_data_quality`** | `file_path`, `columns?` | Deterministic checks across **Completeness**, **Uniqueness**, **Validity**, **Consistency**, and **Temporal consistency** (mixed formats, implausible/future years, inverted date ranges). |
| **`detect_anomalies`** | `file_path`, `columns?`, `methods?`, `iqr_multiplier?` (`1.5`), `modified_z_threshold?` (`3.5`), `limit_per_column?` (`20`), `include_categorical?` (`true`), `rarity_threshold?` (`0.05`) | Runs **IQR** and/or **Modified Z-score (MAD)** across numeric columns **plus** suspected typo and structural pattern anomaly checks on categorical columns (excluding PII columns when redacting). |
| **`detect_pii`** | `file_path`, `columns?` | Scans for emails, phone numbers, IBANs, IPv4 addresses, and personal identifier column names. Returns masked examples by default (`examples_redacted: true`). |
| **`validate_schema`** | `file_path`, `schema_path`, `metadata_path?` | Validates a CSV/Excel dataset against a local `.json` **RDA/RAISE maDMP**, JSON Schema, or Frictionless Table Schema, checks **FAIR metadata alignment**, and detects **GDPR `personal_data` contradictions** (with PII masked). |
| **`preview_cleaning`** | `file_path`, `column`, `operation`, `replacement_value?`, `limit?` (`10`) | Simulates a non-destructive cleaning operation (`trim_whitespace`, `lowercase`, `fill_missing_median`, `replace_placeholders_with_null`, etc.) and returns before/after previews without modifying disk files. |
| **`query_dataset`** | `file_path`, `columns?`, `filter_column?`, `condition?`, `value?`, `offset?` (`0`), `limit?` (`20`, max `50`) | Safely inspects specific rows and columns with filtering (`is_missing`, `not_missing`, `equals`, `not_equals`, `contains`, `greater_than`, `less_than`, `is_non_numeric`) and pagination. Values in PII columns are masked. |
| **`generate_quality_report`** | `file_path`, `columns?` | Runs all deterministic checks locally (no external LLM call) and returns a structured JSON report with `summary`, prioritized `findings` (`F1..Fn` with `severity`, `dimension`, affected columns/rows, masked evidence), and deduplicated `recommendations`. |

---

## 8. Local Processing, Privacy & Security

1. **Fail-closed directory allowlist:** If no `--allowed-dir` (or `RAISE_MCP_ALLOWED_DIRS`) is configured, every file request is denied with `access_denied`.
2. **Path traversal & symlink protection:** Paths are resolved (`Path.resolve`) **before** checking existence, blocking `../` escapes, symlinks pointing outside allowed directories, null bytes, and directories.
3. **Read-only access:** Local datasets are opened strictly read-only (`"rb"`). `raise-mcp` never modifies or deletes your files.
4. **Automatic PII masking:** When `redact_pii=True` (default), sensitive values are masked across `detect_pii`, `profile_dataset`, `query_dataset`, and `generate_quality_report` (e.g., `m***@***.org`, `GR16****695`, `192.168.***.***`).
5. **Resource protection:**
   - Default max file size: **50 MB** (configurable via `--max-file-mb` or `RAISE_MCP_MAX_FILE_MB`).
   - Hard row cap on `query_dataset`: **50 rows per call**.
   - Cell truncation: long text cells are truncated at 200 characters in row previews.
   - Thread-safe **LRU cache** keyed by `(resolved_path, mtime_ns, size)` so repeated tool calls reuse the parsed DataFrame while automatically reloading edited files.
6. **1-based row numbering:** `row_index = 1` always refers to the first data row after the CSV header.

---

## 9. Troubleshooting

| Issue | Likely Cause & Fix |
| :--- | :--- |
| **`command 'raise-mcp' not found`** | The virtual environment's `Scripts/` (Windows) or `bin/` (macOS/Linux) directory is not on your `PATH`. Use the full path to `raise-mcp.exe` / `raise-mcp` in your client config `"command"` field. |
| **`error_type: "access_denied"`** | Either no `--allowed-dir` was set, or the requested CSV is outside your allowed directory (including via symlink or `../`). Add the file's parent folder using `--allowed-dir`. |
| **`error_type: "file_too_large"`** | The CSV exceeds `max_file_mb` (default `50 MB`). Increase it cautiously via `--max-file-mb 100` or `RAISE_MCP_MAX_FILE_MB=100`. |
| **`error_type: "invalid_dataset"`** | The file is empty, has duplicate column headers, cannot be parsed as CSV, or uses an unsupported extension (only `.csv` is supported currently). |
| **Client disconnects or reports JSON-RPC error** | Logs are written strictly to `stderr` so `stdout` stays clean JSON-RPC. Check your client's MCP logs (Cursor: **Output → MCP**, Claude Desktop: `mcp-server-raise-data-quality.log`) for details. |
| **Changes to CSV aren't reflected** | The LRU cache automatically invalidates when `mtime_ns` or file size changes; confirm the file was saved to disk before re-running the tool. |

---

## 10. Running the Test Suite

From the repository root:

```powershell
# RAISE MCP tests (unit, security, 25k-row CSV, CLI & STDIO handshake)
pytest raise-mcp/tests -v

# Existing FastAPI & core tools regression tests
cd ai-agent
pytest tests/test_api_and_assessment.py tests/test_tools_and_sessions.py -v
```
