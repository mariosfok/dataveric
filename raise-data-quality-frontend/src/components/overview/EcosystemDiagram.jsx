// Diagram: DataVeric sits as a pre-processing data quality gate inside the FAIR open-science lifecycle.
export default function EcosystemDiagram() {
  return (
    <div className="ov-panel ov-eco" role="img" aria-label="Open science FAIR ecosystem with DataVeric as a pre-processing data quality gate">
      <div className="ov-eco-outer">
        <span className="ov-mono ov-eco-label">Open science &amp; research infrastructure · FAIR · EOSC</span>

        <div className="ov-eco-suite">
          <span className="ov-mono ov-eco-label">Processing-ready research data lifecycle</span>

          <div className="ov-eco-grid">
            <div className="ov-eco-cell">Data open for processing</div>
            <div className="ov-eco-cell">FAIR-by-Design workflows</div>
            <div className="ov-eco-cell">maDMP &amp; persistent IDs</div>
            <div className="ov-eco-cell">EOSC &amp; GDPR-aware sharing</div>
          </div>

          <div className="ov-eco-us">
            <span className="ov-eco-pulse" aria-hidden="true" />
            <div>
              <strong>DataVeric</strong>
              <span>Pre-processing data quality and governance gate: inspects, validates, and explains dataset quality.</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
