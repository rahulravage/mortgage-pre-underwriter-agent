import { useCallback, useEffect, useState } from "react";
import {
  BACKEND_BASE,
  LoanDossier,
  OverrideReasonCode,
  SpecialistFinding,
  commitLoanToLos,
  fetchLoanDossier,
  inspectFinding,
  overrideFinding,
} from "../api";
import PdfBboxViewer, { BboxHighlight } from "./PdfBboxViewer";

interface CitationConsoleProps {
  loanId: string | null;
  onRefreshQueue: () => void;
}

type LeftTab = "findings" | "rules" | "conditions" | "docs";

const OVERRIDE_REASONS: Array<{ code: OverrideReasonCode; label: string }> = [
  { code: "OCR_MISREAD", label: "OCR_MISREAD — Scan misread by OCR/Vision" },
  { code: "POLICY_EXCEPTION", label: "POLICY_EXCEPTION — Documented compensating factor" },
  { code: "STALE_DOC", label: "STALE_DOC — Superseded document version" },
  { code: "BORROWER_PAIR_SPLIT", label: "BORROWER_PAIR_SPLIT — Belongs to co-borrower pair" },
];

export default function CitationConsole({ loanId, onRefreshQueue }: CitationConsoleProps) {
  const [dossier, setDossier] = useState<LoanDossier | null>(null);
  const [leftTab, setLeftTab] = useState<LeftTab>("findings");
  const [activeDocId, setActiveDocId] = useState<string | null>(null);
  const [activePage, setActivePage] = useState<number>(1);
  const [activeHighlight, setActiveHighlight] = useState<BboxHighlight | null>(null);
  const [activeFindingId, setActiveFindingId] = useState<string | null>(null);
  const [overrideTarget, setOverrideTarget] = useState<SpecialistFinding | null>(null);
  const [overrideValue, setOverrideValue] = useState<string>("");
  const [overrideCode, setOverrideCode] = useState<OverrideReasonCode>("OCR_MISREAD");
  const [overrideNotes, setOverrideNotes] = useState<string>("");
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState<boolean>(false);

  const loadDossier = useCallback(async () => {
    if (!loanId) {
      setDossier(null);
      return;
    }
    try {
      const data = await fetchLoanDossier(loanId);
      setDossier(data);
      setErrorMessage(null);
      if (!activeDocId && data.documents.length > 0) {
        setActiveDocId(data.documents[0].doc_id);
        setActivePage(1);
      }
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : String(err));
    }
  }, [loanId, activeDocId]);

  useEffect(() => {
    setActiveDocId(null);
    setActiveHighlight(null);
    setActiveFindingId(null);
    setStatusMessage(null);
  }, [loanId]);

  useEffect(() => {
    loadDossier();
  }, [loadDossier]);

  if (!loanId) {
    return (
      <section className="card">
        <div className="empty-state">
          Select a loan from the <strong>Loan Queue</strong> to open the Split-Screen Citation
          Console.
        </div>
      </section>
    );
  }

  if (!dossier) {
    return (
      <section className="card">
        {errorMessage ? (
          <div className="alert-strip alert-amber">{errorMessage}</div>
        ) : (
          <div className="empty-state small">Loading Readiness Dossier for {loanId}...</div>
        )}
      </section>
    );
  }

  const activeDoc = dossier.documents.find((d) => d.doc_id === activeDocId) || dossier.documents[0] || null;
  const pdfUrl = activeDoc ? `${BACKEND_BASE}${activeDoc.pdf_url}` : null;

  const handleFindingClick = async (f: SpecialistFinding) => {
    setActiveFindingId(f.finding_id);
    if (f.doc_id) setActiveDocId(f.doc_id);
    setActivePage(f.page_num || 1);
    if (f.bbox) {
      setActiveHighlight({
        x0: f.bbox.x0,
        y0: f.bbox.y0,
        x1: f.bbox.x1,
        y1: f.bbox.y1,
        label: `${f.field_name}: ${f.extracted_value}`,
        amber: f.requires_forced_inspection,
      });
    } else {
      setActiveHighlight(null);
    }

    if (f.requires_forced_inspection && !f.inspected_at) {
      try {
        await inspectFinding(loanId, f.finding_id);
        setStatusMessage(
          `Visually inspected ${f.field_name} (Attempt ${f.attempt_num}, conf ${(f.confidence * 100).toFixed(0)}%).`
        );
        await loadDossier();
        onRefreshQueue();
      } catch (err) {
        setErrorMessage(err instanceof Error ? err.message : String(err));
      }
    }
  };

  const openOverrideModal = (f: SpecialistFinding) => {
    setOverrideTarget(f);
    setOverrideValue(f.extracted_value);
    setOverrideCode("OCR_MISREAD");
    setOverrideNotes("");
  };

  const submitOverride = async () => {
    if (!overrideTarget) return;
    setBusy(true);
    setErrorMessage(null);
    try {
      const res = await overrideFinding(loanId, {
        finding_id: overrideTarget.finding_id,
        new_value: overrideValue,
        reason_code: overrideCode,
        notes: overrideNotes || undefined,
      });
      setStatusMessage(
        `Override logged (${overrideCode}). ${
          res.rules_recalculated ? "Deterministic mcp-rules recalculated." : ""
        }`
      );
      setOverrideTarget(null);
      await loadDossier();
      onRefreshQueue();
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const handleCommit = async () => {
    setBusy(true);
    setErrorMessage(null);
    try {
      const res = await commitLoanToLos(loanId);
      setStatusMessage(
        res.dark_shadow
          ? `Dark Shadow commit recorded (${res.status}) — 0 outbound LOS mutations.`
          : `Committed to Transactional Outbox (${res.idempotency_key}).`
      );
      await loadDossier();
      onRefreshQueue();
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const locked = dossier.commit_lock.locked;
  const ctx = dossier.loan_context;

  return (
    <div className="console-wrapper">
      <div className="console-header card">
        <div>
          <div className="console-title-row">
            <h2 className="section-title">
              {ctx.loan_id} · {String(ctx.mismo_payload?.borrower_full_name || "Borrower")}
            </h2>
            {ctx.complexity_tier && (
              <span className={`badge tier-${ctx.complexity_tier}`}>Tier {ctx.complexity_tier}</span>
            )}
            <span className="badge badge-blue">{ctx.status}</span>
            {locked && (
              <span className="badge badge-amber">
                AMBER COMMIT LOCK ({dossier.commit_lock.uninspected_count} uninspected)
              </span>
            )}
          </div>
          <p className="muted-text">
            Rule Package: <span className="mono-inline">{ctx.rule_pkg_ver}</span> · Model:{" "}
            <span className="mono-inline">{dossier.telemetry.model_snapshot_id}</span> · LLM Cost:{" "}
            <span className="mono-inline">${dossier.telemetry.cost_usd.toFixed(5)}</span> · Python
            Math: <span className="mono-inline">$0.00</span>
          </p>
        </div>

        <div className="console-header-actions">
          {ctx.dossier_pdf_url && (
            <a
              className="btn-secondary"
              href={`${BACKEND_BASE}${ctx.dossier_pdf_url}`}
              target="_blank"
              rel="noreferrer"
            >
              Download Dossier PDF
            </a>
          )}
          <button
            className={`btn-primary ${locked ? "btn-locked" : ""}`}
            disabled={locked || busy || ctx.status === "ESCALATED_HUMAN_UW"}
            title={
              locked
                ? `Inspect flagged Attempt-2 / <92% findings first: ${dossier.commit_lock.uninspected_findings
                    .map((u) => u.field_name)
                    .join(", ")}`
                : "Commit verified Readiness Dossier to LOS via Transactional Outbox"
            }
            onClick={handleCommit}
          >
            {locked
              ? `Commit Locked (${dossier.commit_lock.uninspected_count} to inspect)`
              : busy
              ? "Committing..."
              : "Commit to LOS"}
          </button>
        </div>
      </div>

      {statusMessage && <div className="alert-strip alert-green">{statusMessage}</div>}
      {errorMessage && <div className="alert-strip alert-amber">{errorMessage}</div>}

      <div className="split-screen">
        <section className="card left-pane">
          <div className="sub-tabs">
            <button
              className={`pill-btn ${leftTab === "findings" ? "pill-btn-active" : ""}`}
              onClick={() => setLeftTab("findings")}
            >
              Findings ({dossier.specialist_findings.length})
            </button>
            <button
              className={`pill-btn ${leftTab === "rules" ? "pill-btn-active" : ""}`}
              onClick={() => setLeftTab("rules")}
            >
              Python Rules ({dossier.rule_audit_log.length})
            </button>
            <button
              className={`pill-btn ${leftTab === "conditions" ? "pill-btn-active" : ""}`}
              onClick={() => setLeftTab("conditions")}
            >
              Staged LOEs ({dossier.staged_conditions.length})
            </button>
            <button
              className={`pill-btn ${leftTab === "docs" ? "pill-btn-active" : ""}`}
              onClick={() => setLeftTab("docs")}
            >
              PDFs ({dossier.documents.length})
            </button>
          </div>

          {leftTab === "findings" && (
            <div className="pane-scroll">
              {dossier.specialist_findings.length === 0 ? (
                <div className="empty-state small">
                  {ctx.status === "ESCALATED_HUMAN_UW"
                    ? "Tier 3 Escalated to Senior Underwriter — zero specialist math or extraction executed."
                    : "No specialist findings recorded yet."}
                </div>
              ) : (
                dossier.specialist_findings.map((f) => {
                  const needsClick = f.requires_forced_inspection && !f.inspected_at;
                  const isActive = f.finding_id === activeFindingId;
                  return (
                    <div
                      key={f.finding_id}
                      className={`finding-card ${isActive ? "finding-active" : ""} ${
                        needsClick ? "finding-amber" : ""
                      }`}
                      onClick={() => handleFindingClick(f)}
                    >
                      <div className="finding-top">
                        <div>
                          <span className="badge badge-slate">{f.domain.toUpperCase()}</span>{" "}
                          <strong>{f.field_name}</strong>
                        </div>
                        <span className="finding-value">{f.extracted_value}</span>
                      </div>
                      <div className="finding-meta">
                        <span>
                          {f.filename || "doc"} · p.{f.page_num} · conf {(f.confidence * 100).toFixed(0)}%
                          · Attempt {f.attempt_num}
                        </span>
                        <div className="finding-actions">
                          {needsClick && (
                            <span className="badge badge-amber">CLICK TO INSPECT</span>
                          )}
                          {f.requires_forced_inspection && f.inspected_at && (
                            <span className="badge badge-green">INSPECTED</span>
                          )}
                          <button
                            className="btn-secondary btn-xs"
                            onClick={(e) => {
                              e.stopPropagation();
                              openOverrideModal(f);
                            }}
                          >
                            Override
                          </button>
                        </div>
                      </div>
                      {f.ocr_raw_text && (
                        <div className="ocr-quote">OCR Anchor: “{f.ocr_raw_text}”</div>
                      )}
                      {f.overrides.length > 0 && (
                        <div className="override-note">
                          Overridden ({f.overrides[0].reason_code}): {f.overrides[0].old_value} →{" "}
                          {f.overrides[0].new_value}
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          )}

          {leftTab === "rules" && (
            <div className="pane-scroll">
              {dossier.rule_audit_log.length === 0 ? (
                <div className="empty-state small">No deterministic rule runs recorded.</div>
              ) : (
                dossier.rule_audit_log.map((r) => (
                  <div key={r.audit_id} className="finding-card">
                    <div className="finding-top">
                      <span className="mono-inline">
                        <strong>{r.formula_id}</strong> ({r.rule_pkg_ver})
                      </span>
                      <span className={`badge ${r.pass_fail ? "badge-green" : "badge-amber"}`}>
                        {r.pass_fail ? "PASS" : "FLAGGED"}
                      </span>
                    </div>
                    <div className="sub-meta" style={{ marginTop: 4 }}>
                      ECOA Code: <span className="mono-inline">{r.ecoa_rule_code}</span>
                    </div>
                    <pre className="trace-detail">{JSON.stringify(r.outputs, null, 2)}</pre>
                  </div>
                ))
              )}
            </div>
          )}

          {leftTab === "conditions" && (
            <div className="pane-scroll">
              {dossier.staged_conditions.length === 0 ? (
                <div className="empty-state small">
                  0 staged borrower conditions — clean file with no unnecessary LOEs.
                </div>
              ) : (
                dossier.staged_conditions.map((c) => (
                  <div key={c.condition_id} className="finding-card">
                    <div className="finding-top">
                      <strong>{c.condition_code}</strong>
                      <span
                        className={`badge ${
                          c.status === "CLEARED"
                            ? "badge-green"
                            : c.status === "APPROVED_STAGED"
                            ? "badge-blue"
                            : "badge-amber"
                        }`}
                      >
                        {c.status}
                      </span>
                    </div>
                    <div style={{ fontWeight: 600, marginTop: 4 }}>{c.title}</div>
                    <p className="muted-text" style={{ marginTop: 6, color: "#334155" }}>
                      {c.draft_loe_text}
                    </p>
                    <div className="sub-meta" style={{ marginTop: 6 }}>
                      ECOA: <span className="mono-inline">{c.ecoa_rule_code}</span>
                      {c.cleared_by_doc_id && (
                        <> · Cleared by doc <span className="mono-inline">{c.cleared_by_doc_id.slice(0, 8)}</span></>
                      )}
                    </div>
                  </div>
                ))
              )}
            </div>
          )}

          {leftTab === "docs" && (
            <div className="pane-scroll">
              {dossier.documents.map((d) => (
                <div
                  key={d.doc_id}
                  className={`finding-card ${d.doc_id === activeDoc?.doc_id ? "finding-active" : ""}`}
                  onClick={() => {
                    setActiveDocId(d.doc_id);
                    setActivePage(1);
                    setActiveHighlight(null);
                  }}
                >
                  <div className="finding-top">
                    <span className="mono-inline">{d.filename}</span>
                    <span className="badge badge-slate">{d.doc_type}</span>
                  </div>
                  <div className="sub-meta" style={{ marginTop: 4 }}>
                    OCR: {d.ocr_status} · {d.page_count} page(s) · SHA {d.sha256.slice(0, 10)}...
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="card right-pane">
          <PdfBboxViewer
            pdfUrl={pdfUrl}
            filename={activeDoc?.filename || null}
            pageNum={activePage}
            highlight={activeHighlight}
            onPageChange={(p) => setActivePage(p)}
          />
        </section>
      </div>

      {overrideTarget && (
        <div className="modal-backdrop" onClick={() => setOverrideTarget(null)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3 className="section-title">Human Override · {overrideTarget.field_name}</h3>
            <p className="muted-text">
              Current value: <span className="mono-inline">{overrideTarget.extracted_value}</span>{" "}
              (persisted to <span className="mono-inline">human_overrides</span> &amp; triggers
              deterministic <span className="mono-inline">mcp-rules</span> recalculation if numeric)
            </p>

            <label className="field-label">
              New Value
              <input
                className="text-input"
                value={overrideValue}
                onChange={(e) => setOverrideValue(e.target.value)}
              />
            </label>

            <label className="field-label">
              Override Reason Code (Required Taxonomy)
              <select
                className="text-input"
                value={overrideCode}
                onChange={(e) => setOverrideCode(e.target.value as OverrideReasonCode)}
              >
                {OVERRIDE_REASONS.map((r) => (
                  <option key={r.code} value={r.code}>
                    {r.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="field-label">
              Underwriter Notes
              <textarea
                className="text-input"
                rows={3}
                value={overrideNotes}
                onChange={(e) => setOverrideNotes(e.target.value)}
                placeholder="Document audit rationale..."
              />
            </label>

            <div className="modal-actions">
              <button className="btn-secondary" onClick={() => setOverrideTarget(null)}>
                Cancel
              </button>
              <button className="btn-primary" disabled={busy || !overrideValue.trim()} onClick={submitOverride}>
                {busy ? "Saving..." : "Save Override"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
