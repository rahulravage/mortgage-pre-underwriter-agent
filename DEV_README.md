# Mortgage Pre-Underwriter Agent — Developer & 15-Minute Live Demo Runbook

## Architecture & Docker Workflow
- **6-service Docker stack**: `db` (PostgreSQL 16 `:5432`), `redis` (Redis 7 `:6379`), `mcp-rules` (isolated Python math MCP server `:8001` with **zero LLM keys**), `backend` (FastAPI + LangGraph `PostgresSaver` `:8000`), `mock-los` (HMAC-signed LOS & Chaos Simulator `:8002`), and `frontend` (React 18 + Vite + PDF.js `:5173`).
- Bind mounts (`:delegated`) enable instant hot reload for Python (`uvicorn --reload`) and React (`vite`).
- After adding new `frontend/package.json` dependencies, recreate the anonymous `node_modules` volume with `docker compose up -d -V --force-recreate frontend`.

---

## 1. Clean Boot & First-Time Setup (< 3 Minutes)

1. Copy `.env.example` to `.env` and set your live Google AI Studio key (`LLM_API_KEY`) and pinned model snapshot (`LLM_FAST_MODEL_SNAPSHOT=gemini-3.5-flash-lite`, `LLM_FRONTIER_MODEL_SNAPSHOT=gemini-3.5-flash-lite`):

```bash
cp .env.example .env
```

2. Clean boot from scratch:

```bash
docker compose down -v && docker compose up -d --build
```

3. Verify all services are healthy:

```bash
curl -sf http://localhost:8000/healthz
curl -sf http://localhost:8000/readyz
curl -sf http://localhost:8001/healthz
curl -sf http://localhost:8002/healthz
```

4. Run the full verification suite (MCP unit tests, backend integration tests, 25-file 4-layer evals, and frontend production build):

```bash
docker compose exec mcp-rules pytest tests/unit -v
docker compose exec backend pytest tests/evals/test_golden_suite.py -v
docker compose exec frontend npm run build
```

### Service URLs
- **Citation Console UI:** `http://localhost:5173`
- **Backend API & Swagger:** `http://localhost:8000` (`/docs`)
- **Isolated MCP Rules Server:** `http://localhost:8001`
- **Mock LOS Simulator:** `http://localhost:8002`

---

## 2. 15-Minute Presales Live Demo Runbook (Acts 1–3)

### Pre-Flight (1 Minute)
1. Open `http://localhost:5173`.
2. Click **Reset Demo** in the top header to clear prior runs, checkpoints, and Mock LOS write-backs.
3. Confirm header indicators: **`LOS Pool: 30/30 (100% free)`**, **`Dark Shadow: OFF`**, and **`60s Kill-Switch`** inactive.
4. Open **`Audit & Telemetry`** to verify the **25-File Automated Eval Scorecard** shows `overall_passed: true` (`100%` Layer-2 Python math parity, `0.0%` retry hallucination, `100%` Tier 3 escalation).

---

### Act 1 — Live Webhook to Packaged Readiness Dossier (`FILE-B`, ~4 Minutes)
1. Open **`Mock LOS & Chaos`** and click **Trigger FILE-B** (`LN-2026-0002B · Marcus Vance`).
   - *Optional CLI trigger:* `curl -s -X POST http://localhost:8002/mock-los/trigger/FILE-B | python3 -m json.tool`
2. Switch to **`Loan Queue`** and click the `LN-2026-0002B` row to watch the **Live SSE Execution Trace** stream each LangGraph node in real time:
   - `intake_triage` (PyMuPDF OCR + PII redaction + injection strip)
   - `complexity_router` (live Gemini Flash → **Tier 2**)
   - `parallel_specialists` (`income`, `asset`, `collateral` read-only fan-out)
   - `deterministic_rule_gate` (isolated `mcp-rules` `:8001` Python math → `$0.00` LLM math)
   - `dossier_assembler` (Readiness Dossier PDF + `PENDING_REVIEW` LOEs)
   - Pauses durably in `PostgresSaver` at `hitl_interrupt` (`DOSSIER_READY`).
3. Click **`Inspect`** in the first column to open the **Split-Screen Citation Console**:
   - Review **Python Rules** tab: `$12,000.00/mo` verified qualifying income (`FNMA_B3_3_1_01`), `$6,000.00` 50% threshold flagging `$7,500.00` unsourced deposit (`FNMA_B3_4_2_02`), and `$485.00/mo` undisclosed `APEX AUTO FINANCE` ACH (`FNMA_UNDISCLOSED_DEBT_01`).
   - Review **Staged LOEs** tab: `LOE_LARGE_DEPOSIT` and `UNDISCLOSED_ACH_EXPLANATION` staged strictly as `PENDING_REVIEW` (never auto-emailed to borrower).
   - Click **Download Dossier PDF** to inspect the compiled Underwriting Readiness Dossier.

---

### Act 2 — Visual Trust, Live Delta-Resume, Attempt-2 Commit Lock & Tier 3 Restraint (~6 Minutes)
1. **Visual Provenance (`FILE-B`):** In the Citation Console, click any extracted finding—PDF.js automatically jumps to the exact source page and highlights the normalized `[x0, y0, x1, y1]` bounding box.
2. **Mid-Demo Borrower LOE Delta-Resume (`FILE-B`):**
   - Switch to **`Mock LOS & Chaos`** and click **Upload LOE** on `FILE-B`.
   - Watch `pre_resume_drift_guard` detect the new `BORROWER_LOE` hash, re-run **ONLY** the `asset` specialist (0 replayed Income/Collateral/Router LLM calls), and clear **ONLY** `LOE_LARGE_DEPOSIT` while preserving `UNDISCLOSED_ACH_EXPLANATION`.
3. **Attempt-2 Forced-Inspection Commit Lock (`FILE-C`):**
   - Trigger **FILE-C** (`LN-2026-0003C · Elena Rostova` — degraded raster paystub scan).
   - Open **Inspect** → note the **amber `COMMIT LOCKED`** button (enforced server-side via HTTP 422) and Attempt-2 OCR Anchor Guard badge.
   - Click the flagged amber citation to inspect the scanned paystub bbox—once visually verified, **Commit to LOS** unlocks immediately.
   - Optionally click **Override** on any finding to demonstrate the mandatory 4-code taxonomy (`OCR_MISREAD`, `POLICY_EXCEPTION`, `STALE_DOC`, `BORROWER_PAIR_SPLIT`) with live Python rule recalculation.
4. **Tier 3 Disciplined Restraint (`FILE-D`):**
   - Trigger **FILE-D** (`LN-2026-0004D · Devon Sterling` — multi-entity `1120-S` + `1065` K-1).
   - Verify immediate `ESCALATED_HUMAN_UW` (`workflow.escalate_human_uw`) with **0** math calls and **0** staged conditions.

---

### Act 3 — CIO & CRO Chaos Assurance (~4 Minutes)
1. **Duplicate Webhook Idempotency:** In **`Mock LOS & Chaos`**, click **Fire Duplicate Webhook**—verify `duplicate: true` via Redis dedup and **0** duplicate outbox writes.
2. **HTTP 409 Desktop Lock Conflict & DLQ:** Toggle **Inject 409 Lock** ON in **`Mock LOS & Chaos`**, click **Commit to LOS** on an unlocked loan, then open **`Audit & Telemetry`** → watch the **Transactional Outbox** retry with exponential backoff and move cleanly to `DLQ` (0 lost writes, 0 duplicate mutations). Toggle 409 OFF and commit cleanly to see the write-back appear in **Committed LOS Write-Backs**.
3. **Dark Shadow Mode & 60-Second Kill-Switch:**
   - Toggle **Dark Shadow: ON** in the header → trigger `FILE-A` → pipeline computes full dossier with **0** outbound Mock LOS mutations.
   - Toggle **60s Kill-Switch** ON → trigger any loan → incoming webhook immediately marks `ROUTED_HUMAN_QUEUE` in `<5s`.
4. **CRO / MRM Audit Trail:** Open **`Audit & Telemetry`** to show per-loan LLM token cost vs. **`$0.00` Python Math**, immutable `rule_audit_log` (with exact Fannie Mae `formula_id` and `ecoa_rule_code`), and the 25-file 4-layer Eval Scorecard.

---

## 3. macOS Troubleshooting
- If Vite misses file-change events on macOS bind mounts, uncomment `CHOKIDAR_USEPOLLING=true` in `docker-compose.override.yml` under `frontend`.
- To inspect backend errors without polling noise:

```bash
docker compose logs --tail=500 backend | grep -vE "GET /api/loans|GET /api/system/status|GET /healthz"
```
