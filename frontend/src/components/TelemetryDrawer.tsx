import { useCallback, useEffect, useState } from "react";
import {
  LoanDossier,
  LoanSummary,
  OutboxListResponse,
  SystemStatus,
  fetchLatestEvals,
  fetchLoanDossier,
  fetchOutboxEvents,
  triggerOutboxDispatch,
} from "../api";

interface TelemetryDrawerProps {
  loans: LoanSummary[];
  selectedLoanId: string | null;
  sysStatus: SystemStatus | null;
}

export default function TelemetryDrawer({
  loans,
  selectedLoanId,
  sysStatus,
}: TelemetryDrawerProps) {
  const realLoans = loans.filter((l) => !l.loan_id.startsWith("TEST-"));
  const [inspectLoanId, setInspectLoanId] = useState<string>(
    selectedLoanId || realLoans[0]?.loan_id || ""
  );
  const [dossier, setDossier] = useState<LoanDossier | null>(null);
  const [outbox, setOutbox] = useState<OutboxListResponse | null>(null);
  const [evals, setEvals] = useState<Record<string, unknown> | null>(null);
  const [dispatching, setDispatching] = useState(false);

  useEffect(() => {
    if (selectedLoanId) setInspectLoanId(selectedLoanId);
    else if (!inspectLoanId && realLoans[0]) setInspectLoanId(realLoans[0].loan_id);
  }, [selectedLoanId, realLoans, inspectLoanId]);

  const loadTelemetry = useCallback(async () => {
    try {
      const [ob, ev] = await Promise.all([fetchOutboxEvents(), fetchLatestEvals()]);
      setOutbox(ob);
      setEvals(ev);
      if (inspectLoanId) {
        const dos = await fetchLoanDossier(inspectLoanId);
        setDossier(dos);
      } else {
        setDossier(null);
      }
    } catch {
      // ignore transient errors
    }
  }, [inspectLoanId]);

  useEffect(() => {
    loadTelemetry();
  }, [loadTelemetry]);

  const totalLlmCost = realLoans.reduce((acc, l) => acc + (l.cost_usd || 0), 0);
  const totalTokens = realLoans.reduce((acc, l) => acc + l.tokens_in + l.tokens_out, 0);

  const handleDispatchNow = async () => {
    setDispatching(true);
    try {
      await triggerOutboxDispatch();
      await loadTelemetry();
    } finally {
      setDispatching(false);
    }
  };

  return (
    <div className="panel-stack">
      <div className="kpi-grid">
        <div className="card kpi-card">
          <div className="sub-meta">PIPELINE LLM INFERENCE COST</div>
          <div className="kpi-value">${totalLlmCost.toFixed(5)}</div>
          <div className="muted-text">{totalTokens.toLocaleString()} total tokens (Gemini Flash)</div>
        </div>
        <div className="card kpi-card">
          <div className="sub-meta">DETERMINISTIC PYTHON MATH COST</div>
          <div className="kpi-value" style={{ color: "#166534" }}>
            $0.00
          </div>
          <div className="muted-text">100% isolated mcp-rules · $0.01 Decimal parity</div>
        </div>
        <div className="card kpi-card">
          <div className="sub-meta">LOS CONCURRENCY HEADROOM</div>
          <div className="kpi-value">
            {sysStatus?.concurrency_meter.remaining ?? 30}/{sysStatus?.concurrency_meter.pool_max ?? 30}
          </div>
          <div className="muted-text">
            {sysStatus?.concurrency_meter.throttled
              ? "THROTTLED (>=80% utilized)"
              : "Healthy (>=20% reserved for staff)"}
          </div>
        </div>
        <div className="card kpi-card">
          <div className="sub-meta">OUTBOX STATUS</div>
          <div className="kpi-value">
            {sysStatus?.outbox_summary.DISPATCHED ?? 0} sent / {sysStatus?.outbox_summary.DLQ ?? 0} DLQ
          </div>
          <div className="muted-text">
            Pending: {sysStatus?.outbox_summary.PENDING ?? 0} · Retrying:{" "}
            {sysStatus?.outbox_summary.RETRYING ?? 0}
          </div>
        </div>
      </div>

      <div className="two-col-grid">
        <section className="card">
          <div className="card-header">
            <div>
              <h3 className="section-title">Immutable Python Rule Audit Log (SR 26-2 / ECOA)</h3>
              <p className="muted-text">Inspect deterministic formula inputs, outputs, and ECOA codes</p>
            </div>
            <select
              className="text-input"
              value={inspectLoanId}
              onChange={(e) => setInspectLoanId(e.target.value)}
            >
              <option value="">Select a loan...</option>
              {realLoans.map((l) => (
                <option key={l.loan_id} value={l.loan_id}>
                  {l.loan_id} · {l.borrower_full_name}
                </option>
              ))}
            </select>
          </div>

          {!dossier || dossier.rule_audit_log.length === 0 ? (
            <div className="empty-state small">
              No deterministic rule logs for this loan yet.
            </div>
          ) : (
            <div className="pane-scroll" style={{ maxHeight: 420 }}>
              {dossier.rule_audit_log.map((r) => (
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
                    ECOA: <span className="mono-inline">{r.ecoa_rule_code}</span>
                  </div>
                  <pre className="trace-detail">{JSON.stringify(r.outputs, null, 2)}</pre>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="card">
          <div className="card-header">
            <div>
              <h3 className="section-title">Transactional Outbox &amp; Idempotency Ledger</h3>
              <p className="muted-text">Composite idempotency keys · HTTP 409 backoff &amp; DLQ</p>
            </div>
            <button
              className="btn-secondary btn-xs"
              disabled={dispatching}
              onClick={handleDispatchNow}
            >
              {dispatching ? "Dispatching..." : "Dispatch Now"}
            </button>
          </div>

          {!outbox || outbox.events.length === 0 ? (
            <div className="empty-state small">No outbox rows recorded yet.</div>
          ) : (
            <div className="pane-scroll" style={{ maxHeight: 420 }}>
              {outbox.events.map((ev) => (
                <div key={ev.outbox_id} className="finding-card">
                  <div className="finding-top">
                    <span className="mono-inline">
                      <strong>{ev.loan_id}</strong> · {ev.event_type}
                    </span>
                    <span
                      className={`badge ${
                        ev.status === "DISPATCHED"
                          ? "badge-green"
                          : ev.status === "DLQ"
                          ? "badge-red"
                          : "badge-amber"
                      }`}
                    >
                      {ev.status}
                    </span>
                  </div>
                  <div className="sub-meta" style={{ marginTop: 4 }}>
                    Key: <span className="mono-inline">{ev.idempotency_key}</span>
                  </div>
                  <div className="sub-meta">
                    Attempts: {ev.attempt_count} · Last HTTP: {ev.last_http_status ?? "—"}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>

      <section className="card">
        <h3 className="section-title">25-File Automated Eval Scorecard (Layers 1–4)</h3>
        <p className="muted-text" style={{ marginBottom: 10 }}>
          Loaded from <span className="mono-inline">GET /api/evals/latest</span> (populated by US-21
          pytest golden suite)
        </p>
        <pre className="trace-detail" style={{ maxHeight: 220 }}>
          {JSON.stringify(evals || { available: false }, null, 2)}
        </pre>
      </section>
    </div>
  );
}
