import { useEffect, useMemo, useState } from "react";
import { LoanSummary, TraceEvent, openLoanStream } from "../api";

interface LoanQueueProps {
  loans: LoanSummary[];
  selectedLoanId: string | null;
  onSelectLoan: (loanId: string) => void;
  onOpenConsole: (loanId: string) => void;
  onRefresh: () => void;
}

type TierFilter = "ALL" | "1" | "2" | "3" | "LOCKED";

function formatUsd(val: number | null): string {
  if (val === null || val === undefined) return "—";
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  }).format(val);
}

function statusBadgeClass(status: string): string {
  switch (status) {
    case "DOSSIER_READY":
      return "badge badge-blue";
    case "COMMITTED":
    case "SHADOW_COMMITTED":
      return "badge badge-green";
    case "ESCALATED_HUMAN_UW":
      return "badge badge-purple";
    case "ROUTED_HUMAN_QUEUE":
      return "badge badge-red";
    default:
      return "badge badge-slate";
  }
}

export default function LoanQueue({
  loans,
  selectedLoanId,
  onSelectLoan,
  onOpenConsole,
  onRefresh,
}: LoanQueueProps) {
  const [tierFilter, setTierFilter] = useState<TierFilter>("ALL");
  const [showTestRows, setShowTestRows] = useState(false);
  const [liveTrace, setLiveTrace] = useState<TraceEvent[]>([]);
  const [liveStatus, setLiveStatus] = useState<string>("");
  const [liveNextNodes, setLiveNextNodes] = useState<string[]>([]);

  const filtered = useMemo(() => {
    return loans.filter((l) => {
      if (!showTestRows && l.loan_id.startsWith("TEST-")) return false;
      if (tierFilter === "LOCKED") return l.commit_locked;
      if (tierFilter === "1" || tierFilter === "2" || tierFilter === "3") {
        return String(l.complexity_tier) === tierFilter;
      }
      return true;
    });
  }, [loans, tierFilter, showTestRows]);

  const activeLoanId = selectedLoanId || (filtered[0]?.loan_id ?? null);

  useEffect(() => {
    if (!activeLoanId) {
      setLiveTrace([]);
      setLiveStatus("");
      setLiveNextNodes([]);
      return;
    }
    const es = openLoanStream(
      activeLoanId,
      (events, status, nextNodes) => {
        setLiveTrace(events);
        setLiveStatus(status);
        setLiveNextNodes(nextNodes);
      },
      (evt) => {
        setLiveTrace((prev) => [...prev, evt]);
        if (evt.status) setLiveStatus(evt.status);
        onRefresh();
      }
    );
    return () => es.close();
  }, [activeLoanId]);

  const testRowCount = loans.filter((l) => l.loan_id.startsWith("TEST-")).length;

  return (
    <div className="queue-layout">
      <section className="card">
        <div className="card-header">
          <div>
            <h2 className="section-title">Loan Packaging Pipeline</h2>
            <p className="muted-text">
              Click any row to stream SSE trace · click <strong>Inspect</strong> or double-click to
              open the Split-Screen Citation Console
            </p>
          </div>
          <div className="filter-row">
            {(["ALL", "1", "2", "3", "LOCKED"] as TierFilter[]).map((f) => (
              <button
                key={f}
                className={`pill-btn ${tierFilter === f ? "pill-btn-active" : ""}`}
                onClick={() => setTierFilter(f)}
              >
                {f === "ALL"
                  ? "All"
                  : f === "LOCKED"
                  ? "Commit Locked"
                  : `Tier ${f}`}
              </button>
            ))}
            {testRowCount > 0 && (
              <label className="checkbox-label">
                <input
                  type="checkbox"
                  checked={showTestRows}
                  onChange={(e) => setShowTestRows(e.target.checked)}
                />
                Show pytest rows ({testRowCount})
              </label>
            )}
          </div>
        </div>

        {filtered.length === 0 ? (
          <div className="empty-state">
            No loans in queue matching this filter. Trigger a synthetic loan jacket (Files A–D) from
            the Mock LOS Simulator or API to see live packaging.
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Action</th>
                  <th>Loan / Borrower</th>
                  <th>Tier</th>
                  <th>Status</th>
                  <th>Commit Lock</th>
                  <th>LOEs</th>
                  <th>LLM Cost</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((loan) => {
                  const isSelected = loan.loan_id === activeLoanId;
                  return (
                    <tr
                      key={loan.loan_id}
                      className={isSelected ? "row-selected" : ""}
                      onClick={() => onSelectLoan(loan.loan_id)}
                      onDoubleClick={() => onOpenConsole(loan.loan_id)}
                    >
                      <td>
                        <button
                          className="btn-primary btn-xs"
                          onClick={(e) => {
                            e.stopPropagation();
                            onOpenConsole(loan.loan_id);
                          }}
                        >
                          Inspect
                        </button>
                      </td>
                      <td>
                        <div className="borrower-name">
                          <span className="mono-inline">{loan.loan_id}</span> ·{" "}
                          {loan.borrower_full_name}
                        </div>
                        <div className="sub-meta">
                          {formatUsd(loan.loan_amount)} · {loan.borrower_pair_id}
                        </div>
                      </td>
                      <td>
                        {loan.complexity_tier ? (
                          <span className={`badge tier-${loan.complexity_tier}`}>
                            Tier {loan.complexity_tier}
                          </span>
                        ) : (
                          <span className="badge badge-slate">Pending</span>
                        )}
                      </td>
                      <td>
                        <span className={statusBadgeClass(loan.status)}>{loan.status}</span>
                        {loan.dark_shadow && (
                          <span className="badge badge-dark" style={{ marginLeft: 6 }}>
                            SHADOW
                          </span>
                        )}
                      </td>
                      <td>
                        {loan.commit_locked ? (
                          <span className="badge badge-amber">
                            LOCKED ({loan.uninspected_count})
                          </span>
                        ) : (
                          <span className="badge badge-green">UNLOCKED</span>
                        )}
                      </td>
                      <td className="mono-cell">{loan.pending_conditions_count}</td>
                      <td className="mono-cell">
                        ${loan.cost_usd.toFixed(5)}
                        <div className="sub-meta">
                          {loan.tokens_in + loan.tokens_out} tok · $0 math
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <aside className="card trace-panel">
        <div className="card-header">
          <div>
            <h3 className="section-title">Live SSE Execution Trace</h3>
            <p className="muted-text">
              {activeLoanId ? (
                <>
                  Stream: <span className="mono-inline">{activeLoanId}</span>
                </>
              ) : (
                "Select a loan to stream LangGraph nodes"
              )}
            </p>
          </div>
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            {liveStatus && <span className={statusBadgeClass(liveStatus)}>{liveStatus}</span>}
            {activeLoanId && (
              <button
                className="btn-primary btn-xs"
                onClick={() => onOpenConsole(activeLoanId)}
              >
                Open Console →
              </button>
            )}
          </div>
        </div>

        {liveNextNodes.length > 0 && (
          <div className="pause-banner">
            Paused durably in PostgresSaver at{" "}
            <span className="mono-inline">{liveNextNodes.join(", ")}</span>
          </div>
        )}

        <div className="trace-list">
          {liveTrace.length === 0 ? (
            <div className="empty-state small">No trace events recorded yet for this loan.</div>
          ) : (
            liveTrace.map((evt, idx) => (
              <div key={`${evt.node || evt.event_type}-${idx}`} className="trace-item">
                <div className="trace-item-top">
                  <span className="trace-node">{evt.node || evt.event_type || "event"}</span>
                  <span className="badge badge-slate">{evt.status || "EVENT"}</span>
                </div>
                {evt.detail && Object.keys(evt.detail).length > 0 && (
                  <pre className="trace-detail">{JSON.stringify(evt.detail, null, 2)}</pre>
                )}
                {evt.timestamp && (
                  <div className="trace-time">
                    {new Date(evt.timestamp).toLocaleTimeString()}
                  </div>
                )}
              </div>
            ))
          )}
        </div>
      </aside>
    </div>
  );
}
