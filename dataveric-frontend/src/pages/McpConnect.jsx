import { useMemo, useState } from 'react';
import '../styles/McpConnect.css';

// Supported MCP clients and their exact configuration file schemas/locations
const CLIENTS = [
  {
    id: 'cursor',
    label: 'Cursor',
    rootKey: 'mcpServers',
    includeTypeStdio: false,
    fileHint: '.cursor/mcp.json (project) or ~/.cursor/mcp.json (global)',
    note: 'Restart Cursor or click Refresh in Settings → MCP after saving.',
  },
  {
    id: 'claude',
    label: 'Claude Desktop',
    rootKey: 'mcpServers',
    includeTypeStdio: false,
    fileHint:
      'Windows: %APPDATA%\\Claude\\claude_desktop_config.json · macOS: ~/Library/Application Support/Claude/claude_desktop_config.json',
    note: 'Fully quit Claude Desktop (including the system tray icon) and reopen it.',
  },
  {
    id: 'vscode',
    label: 'VS Code',
    rootKey: 'servers',
    includeTypeStdio: true,
    fileHint: '.vscode/mcp.json (workspace root)',
    note: 'VS Code uses the "servers" key with "type": "stdio". Reload MCP servers from the Command Palette if needed.',
  },
  {
    id: 'antigravity',
    label: 'Antigravity',
    rootKey: 'mcpServers',
    includeTypeStdio: false,
    fileHint: '~/.gemini/config/mcp_config.json',
    note: 'Inspect the connected server and its 8 tools under Additional Options (...) → MCP Servers.',
  },
];

// Eight read-only local tools exposed by the dataveric-mcp Python package (v0.3.0)
const MCP_TOOLS = [
  {
    name: 'profile_dataset',
    tag: 'Profiling',
    description:
      'Summarizes rows, columns, inferred types, missing counts, basic statistics, and distributions with PII samples masked.',
  },
  {
    name: 'assess_data_quality',
    tag: 'Quality',
    description:
      'Runs deterministic checks across Completeness, Uniqueness, Validity, Consistency, and Temporal consistency.',
  },
  {
    name: 'detect_anomalies',
    tag: 'Statistics',
    description:
      'Finds numeric outliers (IQR and Modified Z-score) plus categorical typos and structural pattern anomalies.',
  },
  {
    name: 'detect_pii',
    tag: 'Privacy',
    description:
      'Detects emails, phone numbers, IBANs, IPv4 addresses, and identifier column names without leaking raw values.',
  },
  {
    name: 'validate_schema',
    tag: 'maDMP / FAIR',
    description:
      'Validates CSV/Excel datasets against RDA maDMP, JSON Schema, or Frictionless specs and flags GDPR conflicts.',
  },
  {
    name: 'preview_cleaning',
    tag: 'Cleaning',
    description:
      'Simulates non-destructive cleaning transforms with before/after row previews while keeping original files untouched.',
  },
  {
    name: 'query_dataset',
    tag: 'Inspection',
    description:
      'Filters and paginates rows and columns (capped at 50 rows per call) with automatic PII masking.',
  },
  {
    name: 'generate_quality_report',
    tag: 'Reporting',
    description:
      'Produces a complete local JSON report with prioritized findings, severity levels, affected rows, and recommendations.',
  },
];

// Parse one or more comma-separated folders, normalizing Windows backslashes for valid JSON
function parseAllowedDirs(rawInput) {
  const fallback = ['C:/Users/YourName/Documents/datasets'];
  const parts = rawInput
    .split(',')
    .map((entry) => entry.trim().replace(/\\/g, '/').replace(/\/+$/, ''))
    .filter(Boolean);

  if (parts.length === 0) {
    return fallback;
  }
  return Array.from(new Set(parts));
}

// Build the exact JSON configuration object for the selected client and install method
function buildClientConfig(client, method, datasetDirsInput, maxFileMb) {
  const allowedDirs = parseAllowedDirs(datasetDirsInput);
  const serverConfig = {};

  // VS Code requires an explicit "type": "stdio" field inside each server entry
  if (client.includeTypeStdio) {
    serverConfig.type = 'stdio';
  }

  // Repeat --allowed-dir once per authorized folder
  const dirArgs = allowedDirs.flatMap((dir) => ['--allowed-dir', dir]);

  if (method === 'uvx') {
    serverConfig.command = 'uvx';
    serverConfig.args = ['dataveric-mcp', ...dirArgs];
  } else {
    serverConfig.command = 'dataveric-mcp';
    serverConfig.args = dirArgs;
  }

  serverConfig.env = {
    DATAVERIC_MCP_MAX_FILE_MB: String(maxFileMb),
  };

  return JSON.stringify(
    {
      [client.rootKey]: {
        dataveric: serverConfig,
      },
    },
    null,
    2
  );
}

// Copy helper using the modern Clipboard API with a hidden textarea fallback
async function copyText(text) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const textarea = document.createElement('textarea');
  textarea.value = text;
  textarea.style.position = 'fixed';
  textarea.style.opacity = '0';
  document.body.appendChild(textarea);
  textarea.select();
  document.execCommand('copy');
  document.body.removeChild(textarea);
}

export default function McpConnect() {
  const [clientId, setClientId] = useState('cursor');
  const [method, setMethod] = useState('uvx');
  const [datasetDir, setDatasetDir] = useState('C:/Users/YourName/Documents/datasets');
  const [maxFileMb, setMaxFileMb] = useState('50');
  const [copiedKey, setCopiedKey] = useState('');

  const activeClient = CLIENTS.find((c) => c.id === clientId) || CLIENTS[0];
  const parsedDirs = useMemo(() => parseAllowedDirs(datasetDir), [datasetDir]);
  const primaryDir = parsedDirs[0];

  const configJson = useMemo(
    () => buildClientConfig(activeClient, method, datasetDir, maxFileMb),
    [activeClient, method, datasetDir, maxFileMb]
  );

  // Dynamic example prompts that reuse the user's primary authorized dataset directory
  const examplePrompts = useMemo(
    () => [
      {
        id: 'audit',
        label: 'Full Quality Audit',
        text: `Analyze ${primaryDir}/research_dataset.csv using DataVeric. Identify data quality issues, detect anomalies, check for PII, and generate a comprehensive report.`,
      },
      {
        id: 'anomalies',
        label: 'Anomaly Investigation',
        text: `Run IQR and Modified Z-score anomaly detection on ${primaryDir}/research_dataset.csv with DataVeric and explain which rows stand out.`,
      },
      {
        id: 'pii',
        label: 'Pre-Publish PII Check',
        text: `Check ${primaryDir}/research_dataset.csv for any personally identifiable information (emails, phones, IBANs, identifiers) using DataVeric before I share it.`,
      },
    ],
    [primaryDir]
  );

  async function handleCopy(key, text) {
    try {
      await copyText(text);
      setCopiedKey(key);
      window.setTimeout(() => {
        setCopiedKey((current) => (current === key ? '' : current));
      }, 2000);
    } catch {
      setCopiedKey('');
    }
  }

  return (
    <div className="mcp-page">
      {/* Hero section */}
      <section className="mcp-hero">
        <span className="mcp-kicker">Model Context Protocol · Local STDIO</span>
        <h1 className="mcp-title">
          Connect via <span className="mcp-title-grad">MCP (Local)</span>
        </h1>
        <p className="mcp-subtitle">
          Run DataVeric&apos;s deterministic data quality engine directly inside Cursor, Claude
          Desktop, VS Code, or Antigravity. No Docker, database, or cloud uploads required.
        </p>
        <div className="mcp-badges">
          <span className="mcp-badge">100% Local Processing</span>
          <span className="mcp-badge">CSV &amp; Excel (.xlsx)</span>
          <span className="mcp-badge">Read-Only File Access</span>
          <span className="mcp-badge">Automatic PII Masking</span>
        </div>
      </section>

      {/* Interactive config builder */}
      <section className="mcp-builder" aria-label="MCP Configuration Generator">
        {/* Step 1: AI Client selector */}
        <div className="mcp-step">
          <span className="mcp-step-label">
            <span className="mcp-step-num">1</span>
            Choose your AI client
          </span>
          <div className="mcp-tabs" role="tablist" aria-label="AI clients">
            {CLIENTS.map((client) => (
              <button
                key={client.id}
                type="button"
                role="tab"
                aria-selected={client.id === activeClient.id}
                className={`mcp-tab ${client.id === activeClient.id ? 'is-active' : ''}`}
                onClick={() => setClientId(client.id)}
              >
                {client.label}
              </button>
            ))}
          </div>
        </div>

        {/* Step 2: Method, folder path, and max file limit */}
        <div className="mcp-step">
          <span className="mcp-step-label">
            <span className="mcp-step-num">2</span>
            Configure install method and authorized dataset folder
          </span>
          <div className="mcp-controls-grid">
            <div className="mcp-input-group">
              <div className="mcp-method-toggle" role="group" aria-label="Install method">
                <button
                  type="button"
                  className={`mcp-method-btn ${method === 'uvx' ? 'is-active' : ''}`}
                  onClick={() => setMethod('uvx')}
                >
                  uvx (Recommended)
                </button>
                <button
                  type="button"
                  className={`mcp-method-btn ${method === 'pip' ? 'is-active' : ''}`}
                  onClick={() => setMethod('pip')}
                >
                  pip
                </button>
              </div>
              <span className="mcp-presets">
                {method === 'uvx'
                  ? 'Zero-install isolated runner via uv.'
                  : 'Standard Python install (requires pip step below).'}
              </span>
            </div>

            <div className="mcp-input-group">
              <input
                type="text"
                className="mcp-input"
                value={datasetDir}
                onChange={(e) => setDatasetDir(e.target.value)}
                placeholder="C:/Users/YourName/Documents/datasets, C:/Users/YourName/Desktop"
                aria-label="Allowed dataset directory paths (comma-separated)"
              />
              <span className="mcp-presets">
                For security, dataveric-mcp can only read CSV and Excel files inside listed folders. Separate multiple
                folders with commas.
              </span>
              <div className="mcp-presets">
                <span>Presets:</span>
                <button
                  type="button"
                  className="mcp-preset-btn"
                  onClick={() => setDatasetDir('C:/Users/YourName/Documents/datasets')}
                >
                  Windows
                </button>
                <button
                  type="button"
                  className="mcp-preset-btn"
                  onClick={() =>
                    setDatasetDir('C:/Users/YourName/Documents/datasets, C:/Users/YourName/Desktop')
                  }
                >
                  Windows (Datasets + Desktop)
                </button>
                <button
                  type="button"
                  className="mcp-preset-btn"
                  onClick={() => setDatasetDir('/Users/yourname/Documents/datasets')}
                >
                  macOS / Linux
                </button>
              </div>
            </div>

            <div className="mcp-input-group">
              <select
                className="mcp-select"
                value={maxFileMb}
                onChange={(e) => setMaxFileMb(e.target.value)}
                aria-label="Maximum allowed CSV file size in MB"
              >
                <option value="25">Max 25 MB</option>
                <option value="50">Max 50 MB</option>
                <option value="100">Max 100 MB</option>
              </select>
              <span className="mcp-presets">DATAVERIC_MCP_MAX_FILE_MB</span>
            </div>
          </div>
        </div>

        {/* Optional pip install bar */}
        {method === 'pip' && (
          <div className="mcp-step">
            <span className="mcp-step-label">
              <span className="mcp-step-num">!</span>
              Install the package once
            </span>
            <div className="mcp-install-bar">
              <code>pip install dataveric-mcp</code>
              <button
                type="button"
                className={`mcp-copy-btn mcp-copy-btn--ghost ${
                  copiedKey === 'pip' ? 'is-copied' : ''
                }`}
                onClick={() => handleCopy('pip', 'pip install dataveric-mcp')}
              >
                {copiedKey === 'pip' ? 'Copied!' : 'Copy command'}
              </button>
            </div>
          </div>
        )}

        {/* Step 3: Generated JSON preview */}
        <div className="mcp-step">
          <span className="mcp-step-label">
            <span className="mcp-step-num">3</span>
            Paste into your {activeClient.label} configuration
          </span>
          <div className="mcp-code-panel">
            <div className="mcp-code-header">
              <div className="mcp-file-hint">
                <span className="mcp-file-hint-label">Config file path</span>
                <span className="mcp-file-hint-path">{activeClient.fileHint}</span>
              </div>
              <button
                type="button"
                className={`mcp-copy-btn ${copiedKey === 'config' ? 'is-copied' : ''}`}
                onClick={() => handleCopy('config', configJson)}
              >
                {copiedKey === 'config' ? '✓ Copied!' : 'Copy Config'}
              </button>
            </div>
            <pre className="mcp-code-pre">
              <code>{configJson}</code>
            </pre>
          </div>
          <p className="mcp-client-note">{activeClient.note}</p>
        </div>
      </section>

      {/* Available tools */}
      <section className="mcp-section">
        <div className="mcp-section-head">
          <h2>8 Available Read-Only Tools</h2>
          <p>
            Every tool reuses the shared <code>raise_dq_core</code> library and returns compact,
            verifiable JSON instead of sending raw datasets into LLM context.
          </p>
        </div>
        <div className="mcp-tools-grid">
          {MCP_TOOLS.map((tool) => (
            <article key={tool.name} className="mcp-tool-card">
              <div className="mcp-tool-top">
                <span className="mcp-tool-name">{tool.name}</span>
                <span className="mcp-tool-tag">{tool.tag}</span>
              </div>
              <p>{tool.description}</p>
            </article>
          ))}
        </div>
      </section>

      {/* Example prompts */}
      <section className="mcp-section">
        <div className="mcp-section-head">
          <h2>Example Prompts</h2>
          <p>Click to copy a prompt tailored to your configured dataset folder.</p>
        </div>
        <div className="mcp-prompts-grid">
          {examplePrompts.map((prompt) => (
            <article key={prompt.id} className="mcp-prompt-card">
              <div>
                <div className="mcp-prompt-label">{prompt.label}</div>
                <p className="mcp-prompt-text">&ldquo;{prompt.text}&rdquo;</p>
              </div>
              <button
                type="button"
                className={`mcp-prompt-copy ${copiedKey === prompt.id ? 'is-copied' : ''}`}
                onClick={() => handleCopy(prompt.id, prompt.text)}
              >
                {copiedKey === prompt.id ? '✓ Copied!' : 'Copy prompt'}
              </button>
            </article>
          ))}
        </div>
      </section>

      {/* Security & Privacy */}
      <section className="mcp-security-grid" aria-label="Security and privacy guarantees">
        <article className="mcp-security-card">
          <h3>Directory Allowlist (Fail-Closed)</h3>
          <p>
            Access is restricted strictly to folders passed via <code>--allowed-dir</code>. Path
            traversal (<code>../</code>) and symlink escapes are blocked before checking files.
          </p>
        </article>
        <article className="mcp-security-card">
          <h3>Automatic PII Masking</h3>
          <p>
            Emails, phones, IBANs, IPv4 addresses, and identifier columns are redacted across
            profiles, row previews, PII scans, and JSON reports.
          </p>
        </article>
        <article className="mcp-security-card">
          <h3>No Cloud Uploads</h3>
          <p>
            CSV and Excel (<code>.xlsx</code>) files are opened strictly read-only on your machine
            with <code>pandas</code>, capped by file size limits and a 50-row pagination ceiling.
          </p>
        </article>
      </section>
    </div>
  );
}
