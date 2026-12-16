import { useCallback, useEffect, useState } from "react";
import {
  LoanSummary,
  SystemStatus,
  fetchLoans,
  fetchSystemStatus,
  resetDemoState,
  toggleKillSwitch,
  toggleShadowMode,
} from "./api";
import LoanQueue from "./components/LoanQueue";

type ActiveTab = "queue" | "console" | "mock-los" | "telemetry";

export default function App() {
  const [tab, setTab] = useState<ActiveTab>("queue");
  const [loans, setLoans] = useState<LoanSummary[]>([]);
  const [selectedLoanId, setSelectedLoanId] = useState<string | null>(null);
  const [sysStatus, setSysStatus] = useState<SystemStatus | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [bannerError, setBannerError] = useState<string | null>(null);

  const refreshAll = useCallback(async () => {
    try {
      const [loansRes, sysRes] = await Promise.all([fetchLoans(), fetchSystemStatus()]);
      setLoans(loansRes.loans);
      setSysStatus(sysRes);
      setBannerError(null);
    } catch (err) {
      setBannerError(`Backend sync failed: ${err instanceof Error ? err.message : String(err)}`);
    }
  }, []);

  useEffect(() => {
    refreshAll();
    const id = window.setInterval(refreshAll, 5000);
    return () => window.clearInterval(id);
  }, [refreshAll]);

  const handleShadowToggle = async () => {
    if (!sysStatus) return;
    setBusyAction("shadow");
    try {
      await toggleShadowMode(!sysStatus.dark_shadow_mode.enabled);
      await refreshAll();
    } catch (err) {
      setBannerError(String(err));
    } finally {
      setBusyAction(null);
    }
  };

  const handleKillSwitchToggle = async () => {
    if (!sysStatus) return;
    setBusyAction("kill");
    try {
      await toggleKillSwitch(!sysStatus.kill_switch_enabled.enabled);
      await refreshAll();
    } catch (err) {
      setBannerError(String(err));
    } finally {
      setBusyAction(null);
    }
  };

  const handleResetDemo = async () => {
    setBusyAction("reset");
    try {
      await resetDemoState();
      setSelectedLoanId(null);
      await refreshAll();
    } catch (err) {
      setBannerError(String(err));
    } finally {
      setBusyAction(null);
    }
  };

  const shadowOn = Boolean(sysStatus?.dark_shadow_mode.enabled);
  const killOn = Boolean(sysStatus?.kill_switch_enabled.enabled);
  const meter = sysStatus?.concurrency_meter;

  return (
    <div className="app-shell">
      <header className="top-bar">
        <div className="brand-block">
          <div className="brand-title">Mortgage Pre-Underwriter Agent</div>
          <div className="brand-sub">
            0%-to-95% Readiness Packaging · Zero-LLM-Math (`mcp-rules`) · SR 26-2 / ECOA Audit
          </div>
        </div>

        <div className="header-controls">
          {meter && (
            <div
              className={`meter-pill ${meter.throttled ? "meter-pill-warn" : ""}`}
              title="LOS API Concurrency Pool Headroom (<80% cap)"
            >
              LOS Pool: {meter.remaining}/{meter.pool_max} ({meter.headroom_pct}% free)
            </div>
          )}

          <button
            className={`toggle-btn ${shadowOn ? "toggle-shadow-on" : ""}`}
            onClick={handleShadowToggle}
            disabled={busyAction === "shadow"}
          >
            {shadowOn ? "Dark Shadow: ON" : "Dark Shadow: OFF"}
          </button>

          <button
            className={`toggle-btn ${killOn ? "toggle-kill-on" : "toggle-kill-off"}`}
            onClick={handleKillSwitchToggle}
            disabled={busyAction === "kill"}
          >
            {killOn ? "KILL-SWITCH ACTIVE" : "60s Kill-Switch"}
          </button>

          <button
            className="btn-secondary"
            onClick={handleResetDemo}
            disabled={busyAction === "reset"}
          >
            {busyAction === "reset" ? "Resetting..." : "Reset Demo"}
          </button>
        </div>
      </header>

      {killOn && (
        <div className="alert-strip alert-red">
          EMERGENCY KILL-SWITCH ACTIVE — All incoming LOS webhooks are routing directly to the human
          underwriting queue and outbox dispatch is halted.
        </div>
      )}
      {shadowOn && !killOn && (
        <div className="alert-strip alert-dark">
          DARK SHADOW MODE ACTIVE — Full agentic + Python rule pipeline executes with ZERO outbound
          LOS mutations.
        </div>
      )}
      {bannerError && <div className="alert-strip alert-amber">{bannerError}</div>}

      <nav className="nav-tabs">
        <button
          className={`nav-tab ${tab === "queue" ? "nav-tab-active" : ""}`}
          onClick={() => setTab("queue")}
        >
          Loan Queue ({loans.filter((l) => !l.loan_id.startsWith("TEST-")).length})
        </button>
        <button
          className={`nav-tab ${tab === "console" ? "nav-tab-active" : ""}`}
          onClick={() => setTab("console")}
        >
          Citation Console {selectedLoanId ? `· ${selectedLoanId}` : ""}
        </button>
        <button
          className={`nav-tab ${tab === "mock-los" ? "nav-tab-active" : ""}`}
          onClick={() => setTab("mock-los")}
        >
          Mock LOS &amp; Chaos
        </button>
        <button
          className={`nav-tab ${tab === "telemetry" ? "nav-tab-active" : ""}`}
          onClick={() => setTab("telemetry")}
        >
          Audit &amp; Telemetry
        </button>
      </nav>

      <main className="main-content">
        {tab === "queue" && (
          <LoanQueue
            loans={loans}
            selectedLoanId={selectedLoanId}
            onSelectLoan={(id) => setSelectedLoanId(id)}
            onOpenConsole={(id) => {
              setSelectedLoanId(id);
              setTab("console");
            }}
            onRefresh={refreshAll}
          />
        )}

        {tab === "console" && (
          <section className="card">
            <h2 className="section-title">Split-Screen PDF.js Citation Console (US-18 Next)</h2>
            <p className="muted-text">
              Selected loan: <span className="mono-inline">{selectedLoanId || "None"}</span>. The
              synchronized PDF.js bounding-box viewer, Attempt-2 amber commit lock, and 4-code
              override modal will mount here in US-18.
            </p>
          </section>
        )}

        {tab === "mock-los" && (
          <section className="card">
            <h2 className="section-title">Mock LOS &amp; Chaos Simulator Panel (US-19 Next)</h2>
            <p className="muted-text">
              One-click Files A–D webhook triggers, mid-demo File B LOE upload, Duplicate/409 chaos
              toggles, and Committed LOS Dossier viewer will mount here in US-19.
            </p>
          </section>
        )}

        {tab === "telemetry" && (
          <section className="card">
            <h2 className="section-title">Audit, Cost &amp; Eval Telemetry Drawer (US-20 Next)</h2>
            <p className="muted-text">
              Immutable Python rule logs, per-loan LLM token cost vs. $0.00 Python math, outbox
              idempotency log, and 25-file Eval Scorecard will mount here in US-20.
            </p>
          </section>
        )}
      </main>
    </div>
  );
}
