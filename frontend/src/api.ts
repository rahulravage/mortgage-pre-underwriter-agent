const host = typeof window !== "undefined" ? window.location.hostname : "localhost";

export const BACKEND_BASE = `http://${host}:8000`;
export const MOCK_LOS_BASE = `http://${host}:8002`;

export interface LoanSummary {
  loan_id: string;
  borrower_full_name: string;
  borrower_pair_id: string;
  loan_amount: number | null;
  complexity_tier: number | null;
  status: string;
  dark_shadow: boolean;
  commit_locked: boolean;
  uninspected_count: number;
  pending_conditions_count: number;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
  model_snapshot_id: string;
  updated_at: string | null;
}

export interface SystemFlag {
  enabled: boolean;
  updated_by: string;
  updated_at: string | null;
  reason: string | null;
}

export interface ConcurrencyMeter {
  pool_max: number;
  remaining: number;
  min_reserved: number;
  headroom_pct: number;
  utilization_pct: number;
  throttled: boolean;
}

export interface SystemStatus {
  dark_shadow_mode: SystemFlag;
  kill_switch_enabled: SystemFlag;
  concurrency_meter: ConcurrencyMeter;
  outbox_summary: {
    PENDING: number;
    DISPATCHED: number;
    RETRYING: number;
    DLQ: number;
  };
}

export interface TraceEvent {
  loan_id?: string;
  node?: string;
  event_type?: string;
  status?: string;
  detail?: Record<string, unknown>;
  timestamp?: string;
}

export interface SpecialistFinding {
  finding_id: string;
  borrower_pair_id: string;
  domain: string;
  field_name: string;
  extracted_value: string;
  ocr_span_id: string | null;
  ocr_raw_text: string | null;
  doc_id: string | null;
  filename: string | null;
  page_num: number;
  bbox: { x0: number; y0: number; x1: number; y1: number } | null;
  confidence: number;
  attempt_num: number;
  requires_forced_inspection: boolean;
  inspected_at: string | null;
  inspected_by: string | null;
  overrides: Array<{
    override_id: string;
    actor_id: string;
    old_value: string;
    new_value: string;
    reason_code: string;
    notes: string | null;
    created_at: string | null;
  }>;
}

export interface LoanDossier {
  loan_context: {
    loan_id: string;
    borrower_pair_id: string;
    mismo_payload: Record<string, unknown>;
    los_state_hash: string;
    doc_bundle_sha256: string | null;
    complexity_tier: number | null;
    status: string;
    rule_pkg_ver: string;
    dossier_pdf_available: boolean;
    dossier_pdf_url: string | null;
  };
  documents: Array<{
    doc_id: string;
    doc_type: string;
    filename: string;
    sha256: string;
    page_count: number;
    ocr_status: string;
    pdf_url: string;
  }>;
  specialist_findings: SpecialistFinding[];
  rule_audit_log: Array<{
    audit_id: string;
    formula_id: string;
    rule_pkg_ver: string;
    inputs: Record<string, unknown>;
    outputs: Record<string, unknown>;
    pass_fail: boolean;
    ecoa_rule_code: string;
    executed_at: string | null;
  }>;
  staged_conditions: Array<{
    condition_id: string;
    condition_code: string;
    title: string;
    draft_loe_text: string;
    ecoa_rule_code: string;
    status: string;
    cleared_by_doc_id: string | null;
  }>;
  commit_lock: {
    locked: boolean;
    uninspected_count: number;
    uninspected_findings: Array<{
      finding_id: string;
      domain: string;
      field_name: string;
      extracted_value: string;
      attempt_num: number;
      confidence: number;
    }>;
  };
  outbox_events: Array<{
    outbox_id: string;
    idempotency_key: string;
    event_type: string;
    status: string;
    attempt_count: number;
    last_http_status: number | null;
    created_at: string | null;
  }>;
  telemetry: {
    run_id: string | null;
    model_snapshot_id: string;
    rule_pkg_ver: string;
    dark_shadow: boolean;
    tokens_in: number;
    tokens_out: number;
    cost_usd: number;
    python_math_cost_usd: number;
  };
  workflow_state: {
    next_nodes: string[];
    classification_source: string | null;
    tier_reasons: string[];
    escalation: Record<string, unknown> | null;
    trace_events: TraceEvent[];
  };
}

async function jsonFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      msg = typeof body?.detail === "string" ? body.detail : JSON.stringify(body?.detail || body);
    } catch {
      // keep default
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export function fetchLoans(): Promise<{ count: number; loans: LoanSummary[] }> {
  return jsonFetch(`${BACKEND_BASE}/api/loans`);
}

export function fetchLoanDossier(loanId: string): Promise<LoanDossier> {
  return jsonFetch(`${BACKEND_BASE}/api/loans/${encodeURIComponent(loanId)}/dossier`);
}

export function fetchSystemStatus(): Promise<SystemStatus> {
  return jsonFetch(`${BACKEND_BASE}/api/system/status`);
}

export function toggleShadowMode(enabled: boolean, actorId = "risk_admin_ui") {
  return jsonFetch(`${BACKEND_BASE}/api/system/shadow-mode`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled, actor_id: actorId }),
  });
}

export function toggleKillSwitch(enabled: boolean, actorId = "risk_admin_ui") {
  return jsonFetch(`${BACKEND_BASE}/api/system/kill-switch`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled, actor_id: actorId }),
  });
}

export function resetDemoState() {
  return jsonFetch<{ status: string; loans_deleted: number }>(`${BACKEND_BASE}/api/system/reset-demo`, {
    method: "POST",
  });
}

export type OverrideReasonCode =
  | "OCR_MISREAD"
  | "POLICY_EXCEPTION"
  | "STALE_DOC"
  | "BORROWER_PAIR_SPLIT";

export function inspectFinding(loanId: string, findingId: string, actorId = "uw_console_01") {
  return jsonFetch<{
    finding_id: string;
    inspected_at: string;
    commit_lock: LoanDossier["commit_lock"];
  }>(
    `${BACKEND_BASE}/api/loans/${encodeURIComponent(loanId)}/findings/${encodeURIComponent(findingId)}/inspect`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ actor_id: actorId }),
    }
  );
}

export function overrideFinding(
  loanId: string,
  payload: {
    finding_id: string;
    new_value: string;
    reason_code: OverrideReasonCode;
    actor_id?: string;
    notes?: string;
  }
) {
  return jsonFetch<{
    override_id: string;
    rules_recalculated: boolean;
  }>(`${BACKEND_BASE}/api/loans/${encodeURIComponent(loanId)}/override`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ...payload,
      actor_id: payload.actor_id || "uw_console_01",
    }),
  });
}

export function commitLoanToLos(loanId: string, actorId = "uw_console_01", notes?: string) {
  return jsonFetch<{
    committed: boolean;
    loan_id: string;
    status: string;
    dark_shadow: boolean;
    idempotency_key: string;
    outbox_id: string | null;
    duplicate_commit: boolean;
  }>(`${BACKEND_BASE}/api/loans/${encodeURIComponent(loanId)}/commit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ actor_id: actorId, notes }),
  });
}

export function openLoanStream(
  loanId: string,
  onSnapshot: (events: TraceEvent[], status: string, nextNodes: string[]) => void,
  onTrace: (evt: TraceEvent) => void
): EventSource {
  const es = new EventSource(`${BACKEND_BASE}/api/loans/${encodeURIComponent(loanId)}/stream`);
  es.addEventListener("snapshot", (ev) => {
    try {
      const data = JSON.parse((ev as MessageEvent).data);
      onSnapshot(data.trace_events || [], data.status || "UNKNOWN", data.next_nodes || []);
    } catch {
      // ignore malformed
    }
  });
  es.addEventListener("trace", (ev) => {
    try {
      const data = JSON.parse((ev as MessageEvent).data);
      onTrace(data);
    } catch {
      // ignore malformed
    }
  });
  return es;
}

export interface MockLosState {
  chaos_state: {
    inject_409_lock: boolean;
    concurrency_remaining: number;
  };
  committed_loans: Record<string, number>;
  committed_writebacks: Record<
    string,
    Array<{ received_at: string; payload: Record<string, unknown> }>
  >;
}

export function fetchMockLosState(): Promise<MockLosState> {
  return jsonFetch(`${MOCK_LOS_BASE}/mock-los/state`);
}

export function triggerMockLosFixture(fixtureId: "FILE-A" | "FILE-B" | "FILE-C" | "FILE-D") {
  return jsonFetch<{
    fixture_id: string;
    loan_id: string;
    documents_staged: number;
    loan_created_webhook: { http_status: number; body: unknown };
    document_uploaded_webhook: { http_status: number; body: unknown };
  }>(`${MOCK_LOS_BASE}/mock-los/trigger/${fixtureId}`, { method: "POST" });
}

export function uploadFileBLoe() {
  return jsonFetch<{
    loan_id: string;
    uploaded: string;
    webhook_result: { http_status: number; body: unknown };
  }>(`${MOCK_LOS_BASE}/mock-los/trigger/FILE-B/upload-loe`, { method: "POST" });
}

export function fireDuplicateWebhook(fixtureId: "FILE-A" | "FILE-B" | "FILE-C" | "FILE-D") {
  return jsonFetch<{
    replayed_event_id: string;
    webhook_result: { http_status: number; body: Record<string, unknown> };
  }>(`${MOCK_LOS_BASE}/mock-los/chaos/duplicate/${fixtureId}`, { method: "POST" });
}

export function updateMockLosChaos(cfg: {
  inject_409_lock?: boolean;
  concurrency_remaining?: number;
}) {
  return jsonFetch<{ chaos_state: MockLosState["chaos_state"] }>(`${MOCK_LOS_BASE}/mock-los/chaos`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(cfg),
  });
}

export interface OutboxListResponse {
  count: number;
  concurrency_meter: ConcurrencyMeter;
  events: Array<{
    outbox_id: string;
    idempotency_key: string;
    loan_id: string;
    event_type: string;
    status: string;
    attempt_count: number;
    last_http_status: number | null;
    next_retry_at: string | null;
    created_at: string | null;
  }>;
}

export function fetchOutboxEvents(): Promise<OutboxListResponse> {
  return jsonFetch(`${BACKEND_BASE}/api/outbox`);
}

export function triggerOutboxDispatch() {
  return jsonFetch<Record<string, unknown>>(`${BACKEND_BASE}/api/outbox/dispatch`, {
    method: "POST",
  });
}

export function fetchLatestEvals(): Promise<Record<string, unknown>> {
  return jsonFetch(`${BACKEND_BASE}/api/evals/latest`);
}
