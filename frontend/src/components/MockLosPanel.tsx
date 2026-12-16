import { useCallback, useEffect, useState } from "react";
import {
  MockLosState,
  fetchMockLosState,
  fireDuplicateWebhook,
  triggerMockLosFixture,
  updateMockLosChaos,
  uploadFileBLoe,
} from "../api";

interface MockLosPanelProps {
  onRefreshAll: () => void;
  onJumpToLoan: (loanId: string) => void;
}

const FIXTURES: Array<{
  id: "FILE-A" | "FILE-B" | "FILE-C" | "FILE-D";
  loanId: string;
  tier: string;
  title: string;
  desc: string;
}> = [
  {
    id: "FILE-A",
    loanId: "LN-2026-0001A",
    tier: "Tier 1",
    title: "Sarah Jenkins — Clean W-2 Salaried",
    desc: "$420k loan, $12,500/mo verified W-2, 26.40% DTI, 0 staged conditions.",
  },
  {
    id: "FILE-B",
    loanId: "LN-2026-0002B",
    tier: "Tier 2",
    title: "Marcus Vance — Large Deposit + Hidden ACH",
    desc: "$12k verified vs $14k stated, $7,500 unsourced deposit, $485/mo undisclosed ACH → stages 2 LOEs.",
  },
  {
    id: "FILE-C",
    loanId: "LN-2026-0003C",
    tier: "Tier 2",
    title: "Elena Rostova — Degraded Scan (Attempt-2 Trap)",
    desc: "Image-only scanned paystub → Vision OCR + Attempt-2 OCR Anchor Guard + Amber Commit Lock.",
  },
  {
    id: "FILE-D",
    loanId: "LN-2026-0004D",
    tier: "Tier 3",
    title: "Devon Sterling — Multi-Entity 1120S / 1065 K-1",
    desc: "Immediate Senior Underwriter escalation (`workflow.escalate_human_uw`), 0 math, 0 LOEs.",
  },
];

export default function MockLosPanel({ onRefreshAll, onJumpToLoan }: MockLosPanelProps) {
  const [losState, setLosState] = useState<MockLosState | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [log, setLog] = useState<string[]>([]);

  const loadState = useCallback(async () => {
    try {
      const s = await fetchMockLosState();
      setLosState(s);
    } catch (err) {
      setLog((prev) => [`Error fetching Mock LOS state: ${String(err)}`, ...prev.slice(0, 14)]);
    }
  }, []);

  useEffect(() => {
    loadState();
    const id = window.setInterval(loadState, 4000);
    return () => window.clearInterval(id);
  }, [loadState]);

  const appendLog = (msg: string) => {
    setLog((prev) => [`[${new Date().toLocaleTimeString()}] ${msg}`, ...prev.slice(0, 14)]);
  };

  const handleTrigger = async (id: "FILE-A" | "FILE-B" | "FILE-C" | "FILE-D") => {
    setBusy(id);
    try {
      const res = await triggerMockLosFixture(id);
      appendLog(
        `Triggered ${id} (${res.loan_id}) — staged ${res.documents_staged} PDFs, webhook HTTP ${res.document_uploaded_webhook.http_status}`
      );
      onRefreshAll();
      await loadState();
    } catch (err) {
      appendLog(`Trigger ${id} failed: ${String(err)}`);
    } finally {
      setBusy(null);
    }
  };

  const handleUploadLoe = async () => {
    setBusy("LOE");
    try {
      const res = await uploadFileBLoe();
      appendLog(
        `Uploaded ${res.uploaded} for ${res.loan_id} (HTTP ${res.webhook_result.http_status}) — triggers asset-only delta-resume!`
      );
      onRefreshAll();
    } catch (err) {
      appendLog(`LOE upload failed: ${String(err)}`);
    } finally {
      setBusy(null);
    }
  };

  const handleDuplicate = async (id: "FILE-A" | "FILE-B" | "FILE-C" | "FILE-D") => {
    setBusy(`DUP-${id}`);
    try {
      const res = await fireDuplicateWebhook(id);
      const dup = Boolean(res.webhook_result?.body?.duplicate);
      appendLog(
        `Replayed ${res.replayed_event_id} (${id}) -> HTTP ${res.webhook_result.http_status}, duplicate=${dup} (0 duplicate workflows)`
      );
    } catch (err) {
      appendLog(`Duplicate replay failed: ${String(err)}`);
    } finally {
      setBusy(null);
    }
  };

  const handleToggle409 = async () => {
    if (!losState) return;
    setBusy("409");
    try {
      const next = !losState.chaos_state.inject_409_lock;
      await updateMockLosChaos({ inject_409_lock: next });
      appendLog(`HTTP 409 Encompass Desktop Lock Injection set to ${next ? "ON" : "OFF"}`);
      await loadState();
    } catch (err) {
      appendLog(`409 toggle failed: ${String(err)}`);
    } finally {
      setBusy(null);
    }
  };

  const handleConcurrency = async (remaining: number) => {
    setBusy(`CONC-${remaining}`);
    try {
      await updateMockLosChaos({ concurrency_remaining: remaining });
      appendLog(`Mock LOS X-Concurrency-Limit-Remaining set to ${remaining}/30`);
      await loadState();
      onRefreshAll();
    } catch (err) {
      appendLog(`Concurrency update failed: ${String(err)}`);
    } finally {
      setBusy(null);
    }
  };

  const lock409 = Boolean(losState?.chaos_state.inject_409_lock);
  const rem = losState?.chaos_state.concurrency_remaining ?? 30;
  const committedEntries = Object.entries(losState?.committed_writebacks || {});

  return (
    <div className="panel-stack">
      <section className="card">
        <div className="card-header">
          <div>
            <h2 className="section-title">Act 1 &amp; 2 — Live Mock LOS Webhook Triggers (:8002)</h2>
            <p className="muted-text">
              Fires real HMAC-SHA256 signed webhooks with synthetic PDFs into Backend (:8000) →
              PyMuPDF OCR → Live Gemini Flash → Isolated Python mcp-rules
            </p>
          </div>
          <button
            className="btn-primary"
            disabled={busy !== null}
            onClick={handleUploadLoe}
          >
            {busy === "LOE" ? "Uploading LOE..." : "Upload Borrower LOE (FILE-B Delta-Resume)"}
          </button>
        </div>

        <div className="fixture-grid">
          {FIXTURES.map((fx) => (
            <div key={fx.id} className="fixture-card">
              <div className="finding-top">
                <span className="mono-inline">
                  <strong>{fx.id}</strong> · {fx.loanId}
                </span>
                <span className="badge badge-blue">{fx.tier}</span>
              </div>
              <div style={{ fontWeight: 600, marginTop: 6 }}>{fx.title}</div>
              <p className="muted-text" style={{ marginTop: 4 }}>
                {fx.desc}
              </p>
              <div className="fixture-actions">
                <button
                  className="btn-primary btn-xs"
                  disabled={busy !== null}
                  onClick={() => handleTrigger(fx.id)}
                >
                  {busy === fx.id ? "Triggering..." : `Trigger ${fx.id}`}
                </button>
                <button
                  className="btn-secondary btn-xs"
                  onClick={() => onJumpToLoan(fx.loanId)}
                >
                  Open in Console
                </button>
              </div>
            </div>
          ))}
        </div>
      </section>

      <div className="two-col-grid">
        <section className="card">
          <h3 className="section-title">Act 3 — CIO &amp; CRO Chaos Fault Injectors</h3>
          <p className="muted-text" style={{ marginBottom: 12 }}>
            Test live Redis deduplication, &lt;80% concurrency throttling, and HTTP 409 lock retry /
            DLQ
          </p>

          <div className="chaos-buttons">
            <button
              className="btn-secondary"
              disabled={busy !== null}
              onClick={() => handleDuplicate("FILE-B")}
            >
              Fire Duplicate Webhook (FILE-B)
            </button>
            <button
              className={`toggle-btn ${lock409 ? "toggle-kill-on" : ""}`}
              style={!lock409 ? { background: "#fff", color: "#991b1b", borderColor: "#fca5a5" } : undefined}
              disabled={busy !== null}
              onClick={handleToggle409}
            >
              {lock409 ? "409 Lock Conflict: ACTIVE" : "Inject 409 Lock Conflict"}
            </button>
            <button
              className="btn-secondary"
              disabled={busy !== null}
              onClick={() => handleConcurrency(rem < 6 ? 30 : 5)}
            >
              {rem < 6 ? "Restore Concurrency Pool (30/30)" : "Simulate Low Concurrency (5/30 free)"}
            </button>
          </div>

          <div className="log-box">
            {log.length === 0 ? (
              <div className="muted-text">Mock LOS action log will appear here...</div>
            ) : (
              log.map((line, i) => (
                <div key={i} className="mono-inline" style={{ marginBottom: 4 }}>
                  {line}
                </div>
              ))
            )}
          </div>
        </section>

        <section className="card">
          <div className="card-header">
            <div>
              <h3 className="section-title">Committed LOS Write-Backs Received (:8002)</h3>
              <p className="muted-text">
                Dispatched from Backend Transactional Outbox after human underwriter commit
              </p>
            </div>
            <span className="badge badge-green">{committedEntries.length} loan(s)</span>
          </div>

          {committedEntries.length === 0 ? (
            <div className="empty-state small">
              No dossiers committed to Mock LOS yet. Inspect a loan and click{" "}
              <strong>Commit to LOS</strong> to watch the Transactional Outbox dispatch here.
            </div>
          ) : (
            <div className="pane-scroll" style={{ maxHeight: 340 }}>
              {committedEntries.map(([loanId, writes]) => (
                <div key={loanId} className="finding-card">
                  <div className="finding-top">
                    <span className="mono-inline">
                      <strong>{loanId}</strong>
                    </span>
                    <span className="badge badge-green">{writes.length} commit(s)</span>
                  </div>
                  <pre className="trace-detail">{JSON.stringify(writes[writes.length - 1], null, 2)}</pre>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
