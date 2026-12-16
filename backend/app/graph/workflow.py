import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import json
import logging
from typing import Any
import uuid

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from psycopg_pool import ConnectionPool
import redis

from app.config import settings
from app.db.models import Loan, LoanDocument, OcrSpan, SystemConfig, WorkflowRun
from app.db.session import SessionLocal
from app.graph.agents import run_parallel_specialists
from app.graph.rule_gate import assemble_dossier_and_stage_conditions, execute_deterministic_rule_gate
from app.graph.state import DomainName, PreUWGraphState
from app.llm.client import call_gemini_json, is_llm_configured
from app.ocr.extractor import extract_loan_documents

logger = logging.getLogger(__name__)

RULE_PKG_VER = "fnma-2026.1"

DOC_TYPE_TO_DOMAINS: dict[str, list[DomainName]] = {
    "PAYSTUB": ["income"],
    "W2": ["income"],
    "TAX_RETURN": ["income"],
    "VOE": ["income"],
    "BANK_STATEMENT": ["asset"],
    "BORROWER_LOE": ["asset"],
    "GIFT_LETTER": ["asset"],
    "CREDIT_REPORT": ["asset"],
    "ASSET_STATEMENT": ["asset"],
    "APPRAISAL": ["collateral"],
    "TITLE_COMMITMENT": ["collateral"],
    "PURCHASE_CONTRACT": ["collateral"],
    "INSURANCE": ["collateral"],
    "FORM_1003": ["income", "asset", "collateral"],
}

MISMO_INCOME_KEYS = {
    "stated_base_monthly_income",
    "stated_bonus_ot_monthly_income",
    "self_employed_pct",
}
MISMO_ASSET_KEYS = {
    "stated_liquid_assets_total",
    "required_cash_to_close",
    "required_reserve_months",
    "stated_monthly_non_housing_debts",
}
MISMO_COLLATERAL_KEYS = {
    "loan_amount",
    "purchase_price",
    "appraised_value",
    "ltv_pct",
    "stated_monthly_housing_piti",
    "interest_rate_pct",
    "program_type",
}

_pool: ConnectionPool | None = None
_checkpointer: PostgresSaver | None = None
_compiled_graph = None


def _get_checkpointer() -> PostgresSaver:
    global _pool, _checkpointer
    if _checkpointer is None:
        _pool = ConnectionPool(
            conninfo=settings.database_url,
            max_size=10,
            kwargs={"autocommit": True, "prepare_threshold": 0},
        )
        _checkpointer = PostgresSaver(_pool)
        _checkpointer.setup()
    return _checkpointer


def _publish_trace_event(loan_id: str, node: str, status: str, detail: dict[str, Any] | None = None) -> dict[str, Any]:
    evt = {
        "loan_id": loan_id,
        "node": node,
        "status": status,
        "detail": detail or {},
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    try:
        r = redis.from_url(settings.redis_url, decode_responses=True)
        r.publish(f"loan_events:{loan_id}", json.dumps(evt))
    except Exception as exc:
        logger.warning("Redis SSE publish skipped for %s: %s", loan_id, exc)
    return evt


def _is_dark_shadow_enabled(db) -> bool:
    row = db.get(SystemConfig, "dark_shadow_mode")
    if not row or not isinstance(row.config_value, dict):
        return False
    return bool(row.config_value.get("enabled", False))


def _run_async(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        return ex.submit(asyncio.run, coro).result()


def _domains_for_document(doc_type: str, filename: str) -> list[DomainName]:
    dt = (doc_type or "").upper()
    if dt in DOC_TYPE_TO_DOMAINS:
        return list(DOC_TYPE_TO_DOMAINS[dt])
    low = (filename or "").lower()
    if any(k in low for k in ("loe", "deposit", "bank", "bill_of_sale", "credit", "asset", "gift")):
        return ["asset"]
    if any(k in low for k in ("paystub", "w2", "w-2", "tax", "income", "voe")):
        return ["income"]
    if any(k in low for k in ("appraisal", "title", "purchase", "contract", "insurance")):
        return ["collateral"]
    return ["income", "asset", "collateral"]


def _domains_for_mismo_diff(old_mismo: dict[str, Any], new_mismo: dict[str, Any]) -> set[DomainName]:
    changed_keys = {
        k for k in (set(old_mismo.keys()) | set(new_mismo.keys())) if old_mismo.get(k) != new_mismo.get(k)
    }
    dirty: set[DomainName] = set()
    if changed_keys & MISMO_INCOME_KEYS:
        dirty.add("income")
    if changed_keys & MISMO_ASSET_KEYS:
        dirty.add("asset")
    if changed_keys & MISMO_COLLATERAL_KEYS:
        dirty.add("collateral")
    if changed_keys and not dirty:
        dirty.update({"income", "asset", "collateral"})
    return dirty


def intake_triage_node(state: PreUWGraphState) -> PreUWGraphState:
    """Node 1: Load loan + documents from Postgres, ensure OCR is complete, build doc_manifest."""
    loan_id = state["loan_id"]
    db = SessionLocal()
    try:
        loan = db.get(Loan, loan_id)
        if not loan:
            raise ValueError(f"Loan not found: {loan_id}")

        extract_loan_documents(db, loan_id, force=False)

        docs = (
            db.query(LoanDocument)
            .filter(LoanDocument.loan_id == loan_id)
            .order_by(LoanDocument.filename.asc())
            .all()
        )
        manifest = [
            {
                "doc_id": str(d.doc_id),
                "doc_type": d.doc_type,
                "filename": d.filename,
                "sha256": d.sha256,
                "page_count": d.page_count,
                "ocr_status": d.ocr_status,
                "storage_uri": d.storage_uri,
                "borrower_pair_id": d.borrower_pair_id,
            }
            for d in docs
        ]

        dark_shadow = _is_dark_shadow_enabled(db)
        run = WorkflowRun(
            run_id=uuid.uuid4(),
            loan_id=loan_id,
            thread_id=loan_id,
            model_snapshot_id=settings.llm_fast_model_snapshot,
            rule_pkg_ver=RULE_PKG_VER,
            status="RUNNING",
            dark_shadow=dark_shadow,
        )
        db.add(run)
        loan.status = "TRIAGING"
        db.commit()

        loan_context = {
            "loan_id": loan.loan_id,
            "borrower_pair_id": loan.borrower_pair_id,
            "mismo_payload": loan.mismo_payload or {},
            "los_state_hash": loan.los_state_hash,
            "doc_bundle_sha256": loan.doc_bundle_sha256,
            "complexity_tier": loan.complexity_tier,
            "rule_pkg_ver": RULE_PKG_VER,
            "run_id": str(run.run_id),
            "dark_shadow": dark_shadow,
        }
    finally:
        db.close()

    trace = list(state.get("trace_events") or [])
    trace.append(
        _publish_trace_event(
            loan_id,
            "intake_triage",
            "COMPLETED",
            {"doc_count": len(manifest)},
        )
    )
    return {
        "loan_context": loan_context,
        "doc_manifest": manifest,
        "specialist_findings": state.get("specialist_findings") or {},
        "rule_audit_log": state.get("rule_audit_log") or [],
        "staged_conditions": state.get("staged_conditions") or [],
        "retry_budget": state.get("retry_budget") or {},
        "dirty_domains": ["income", "asset", "collateral"],
        "hitl_state": state.get("hitl_state") or {},
        "escalation": None,
        "status": "TRIAGED",
        "trace_events": trace,
    }


def complexity_router_node(state: PreUWGraphState) -> PreUWGraphState:
    """
    Node 2: Complexity Tiering (FR-02).
    Uses live Gemini Flash (temperature=0.0) to classify Tier 1 / Tier 2 / Tier 3 from
    redacted OCR spans + MISMO payload, backed by a deterministic Tier-3 K-1 safety floor.
    """
    loan_id = state["loan_id"]
    loan_context = dict(state["loan_context"])
    manifest = state.get("doc_manifest") or []
    mismo = loan_context.get("mismo_payload") or {}

    doc_types = {d["doc_type"] for d in manifest}
    ocr_statuses = {d["ocr_status"] for d in manifest}

    db = SessionLocal()
    try:
        spans = (
            db.query(OcrSpan)
            .join(LoanDocument, OcrSpan.doc_id == LoanDocument.doc_id)
            .filter(LoanDocument.loan_id == loan_id, OcrSpan.is_injection_stripped.is_(False))
            .order_by(OcrSpan.page_num.asc(), OcrSpan.bbox_y0.asc())
            .all()
        )
        full_text_lower = " ".join(s.raw_text.lower() for s in spans)
        sample_ocr = "\n".join(s.raw_text for s in spans[:180])

        k1_safety_floor = (
            "K1_1120S" in doc_types
            or "K1_1065" in doc_types
            or "schedule k-1" in full_text_lower
            or "form 1120-s" in full_text_lower
            or "form 1065" in full_text_lower
            or float(mismo.get("self_employed_pct") or 0) >= 25.0
        )

        classification_source = "heuristic_fallback_no_api_key"
        llm_metrics: dict[str, Any] = {}
        tier = 1
        reasons: list[str] = []

        if is_llm_configured():
            system_instruction = (
                "You are a US residential mortgage intake complexity classifier. "
                "Classify the loan into exactly one tier:\n"
                "- Tier 1: Clean W-2 salaried borrower, native legible documents, no large unsourced deposits, no undisclosed recurring debts, no variable/self-employment complexity.\n"
                "- Tier 2: Bonus/overtime, Schedule E rental, stated-vs-verified income gap, large unsourced bank deposits, recurring undisclosed ACH debits, or degraded/image-only scans needing Vision OCR.\n"
                "- Tier 3: Multi-entity self-employment (Form 1120-S, Form 1065, Schedule K-1), >=25% business ownership, complex trusts, or manual underwrites.\n"
                'Return strict JSON: {"complexity_tier": 1|2|3, "reasons": ["concise evidence-backed reason"]}.'
            )
            prompt = (
                f"MISMO_PAYLOAD: {json.dumps(mismo)}\n"
                f"DOC_MANIFEST: {json.dumps([{'filename': d['filename'], 'doc_type': d['doc_type'], 'ocr_status': d['ocr_status']} for d in manifest])}\n"
                f"REDACTED_OCR_EXCERPT:\n{sample_ocr}\n"
            )
            llm_res = _run_async(
                call_gemini_json(
                    prompt=prompt,
                    system_instruction=system_instruction,
                    model=settings.llm_fast_model_snapshot,
                )
            )
            tier = max(1, min(3, int(llm_res.data.get("complexity_tier", 2))))
            reasons = [str(r) for r in (llm_res.data.get("reasons") or []) if r]
            classification_source = f"llm:{llm_res.model_snapshot_id}"
            llm_metrics = {
                "tokens_in": llm_res.tokens_in,
                "tokens_out": llm_res.tokens_out,
                "cost_usd": str(llm_res.cost_usd),
                "latency_ms": llm_res.latency_ms,
            }

            run_id = loan_context.get("run_id")
            if run_id:
                run = db.get(WorkflowRun, uuid.UUID(run_id))
                if run:
                    run.tokens_in = (run.tokens_in or 0) + llm_res.tokens_in
                    run.tokens_out = (run.tokens_out or 0) + llm_res.tokens_out
                    run.cost_usd = (run.cost_usd or Decimal("0.000000")) + llm_res.cost_usd
        else:
            if k1_safety_floor:
                tier = 3
                reasons.append("Schedule K-1 / 1120-S / 1065 or >=25% self-employment detected")
            elif "NEEDS_VISION_OCR" in ocr_statuses or "VISION_OCR_COMPLETED" in ocr_statuses:
                tier = 2
                reasons.append("Image-only / degraded scan requires Vision OCR & Attempt-2 guard")
            elif any(kw in full_text_lower for kw in ("schedule e", "bonus", "overtime", "gift letter")):
                tier = 2
                reasons.append("Variable income, Schedule E, or gift funds detected")
            else:
                tier = 1
                reasons.append("Clean W-2 salaried borrower with native OCR spans")

        if k1_safety_floor and tier < 3:
            tier = 3
            reasons.append("Safety floor enforced: K-1 / 1120-S / 1065 requires Tier 3 human underwriting")

        if ("NEEDS_VISION_OCR" in ocr_statuses or "VISION_OCR_COMPLETED" in ocr_statuses) and tier < 2:
            tier = 2
            reasons.append("Safety floor enforced: image-only scan requires Tier 2 Vision OCR & Attempt-2 guard")

        loan = db.get(Loan, loan_id)
        if loan:
            loan.complexity_tier = tier
            db.commit()
    finally:
        db.close()

    loan_context["complexity_tier"] = tier
    loan_context["tier_reasons"] = reasons
    loan_context["classification_source"] = classification_source

    trace = list(state.get("trace_events") or [])
    trace.append(
        _publish_trace_event(
            loan_id,
            "complexity_router",
            "COMPLETED",
            {
                "complexity_tier": tier,
                "classification_source": classification_source,
                "reasons": reasons,
                **llm_metrics,
            },
        )
    )
    return {
        "loan_context": loan_context,
        "trace_events": trace,
    }


def _route_by_complexity(state: PreUWGraphState) -> str:
    tier = int((state.get("loan_context") or {}).get("complexity_tier") or 1)
    return "escalate_human_uw" if tier >= 3 else "parallel_specialists"


def escalate_human_uw_node(state: PreUWGraphState) -> PreUWGraphState:
    """Tier 3 terminal node: immediate escalation to Senior Underwriter, 0 math, 0 staged conditions."""
    loan_id = state["loan_id"]
    loan_context = state["loan_context"]
    reasons = loan_context.get("tier_reasons") or ["Tier 3 complex underwriting file"]

    db = SessionLocal()
    try:
        loan = db.get(Loan, loan_id)
        if loan:
            loan.status = "ESCALATED_HUMAN_UW"
        run_id = loan_context.get("run_id")
        if run_id:
            run = db.get(WorkflowRun, uuid.UUID(run_id))
            if run:
                run.status = "ESCALATED_HUMAN_UW"
                run.completed_at = datetime.now(timezone.utc)
        db.commit()
    finally:
        db.close()

    escalation = {
        "event_type": "workflow.escalate_human_uw",
        "loan_id": loan_id,
        "complexity_tier": 3,
        "reasons": reasons,
        "math_executed": False,
        "staged_conditions_count": 0,
    }
    trace = list(state.get("trace_events") or [])
    trace.append(_publish_trace_event(loan_id, "escalate_human_uw", "ESCALATED_HUMAN_UW", escalation))

    return {
        "escalation": escalation,
        "status": "ESCALATED_HUMAN_UW",
        "staged_conditions": [],
        "rule_audit_log": [],
        "trace_events": trace,
    }


def parallel_specialists_node(state: PreUWGraphState) -> PreUWGraphState:
    """
    Node 3 (US-11): Fan out concurrently to Income, Asset, and Collateral read-only specialists
    using pinned Gemini Flash (temperature=0.0), bounded max_attempts=2, and mcp-rules Anchor Guard.
    On delta-resume, runs ONLY `dirty_domains` so untouched specialist slices incur 0 LLM replays.
    """
    loan_id = state["loan_id"]
    loan_context = state["loan_context"]
    borrower_pair_id = loan_context.get("borrower_pair_id", "BP-01")
    dirty_domains = state.get("dirty_domains") or ["income", "asset", "collateral"]
    run_id = loan_context.get("run_id")

    trace = list(state.get("trace_events") or [])

    if not is_llm_configured():
        db = SessionLocal()
        try:
            loan = db.get(Loan, loan_id)
            if loan:
                loan.status = "AWAITING_LLM_API_KEY"
            if run_id:
                run = db.get(WorkflowRun, uuid.UUID(run_id))
                if run:
                    run.status = "AWAITING_LLM_API_KEY"
            db.commit()
        finally:
            db.close()

        trace.append(
            _publish_trace_event(
                loan_id,
                "parallel_specialists",
                "AWAITING_LLM_API_KEY",
                {"message": "Set LLM_API_KEY in .env to run live Gemini Flash specialists"},
            )
        )
        return {
            "status": "AWAITING_LLM_API_KEY",
            "trace_events": trace,
        }

    spec_res = _run_async(
        run_parallel_specialists(
            loan_id=loan_id,
            borrower_pair_id=borrower_pair_id,
            mismo_payload=loan_context.get("mismo_payload") or {},
            dirty_domains=dirty_domains,
            run_id=run_id,
        )
    )

    existing_findings = dict(state.get("specialist_findings") or {})
    bp_slice = dict(existing_findings.get(borrower_pair_id) or {})
    retry_budget = dict(state.get("retry_budget") or {})

    for domain, dom_out in spec_res["domains"].items():
        bp_slice[domain] = dom_out
        retry_budget[f"{domain}_specialist"] = {
            "attempts_used": dom_out["attempt_num"],
            "max_attempts": dom_out["max_attempts"],
        }
    existing_findings[borrower_pair_id] = bp_slice

    db = SessionLocal()
    try:
        loan = db.get(Loan, loan_id)
        if loan:
            loan.status = "SPECIALISTS_COMPLETED"
        if run_id:
            run = db.get(WorkflowRun, uuid.UUID(run_id))
            if run:
                run.status = "SPECIALISTS_COMPLETED"
        db.commit()
    finally:
        db.close()

    trace.append(
        _publish_trace_event(
            loan_id,
            "parallel_specialists",
            "COMPLETED",
            {
                "domains_executed": list(spec_res["domains"].keys()),
                "findings_per_domain": {d: len(v["findings"]) for d, v in spec_res["domains"].items()},
                "attempts_per_domain": {d: v["attempt_num"] for d, v in spec_res["domains"].items()},
                "tokens_in": spec_res["tokens_in"],
                "tokens_out": spec_res["tokens_out"],
                "cost_usd": spec_res["cost_usd"],
            },
        )
    )

    return {
        "specialist_findings": existing_findings,
        "retry_budget": retry_budget,
        "dirty_domains": [],
        "status": "SPECIALISTS_COMPLETED",
        "trace_events": trace,
    }


def deterministic_rule_gate_node(state: PreUWGraphState) -> PreUWGraphState:
    """Node 4 (US-12): Invoke isolated mcp-rules calculators and persist immutable rule_audit_log."""
    loan_id = state["loan_id"]
    loan_context = state["loan_context"]
    borrower_pair_id = loan_context.get("borrower_pair_id", "BP-01")

    audit_entries = _run_async(
        execute_deterministic_rule_gate(
            loan_id=loan_id,
            borrower_pair_id=borrower_pair_id,
            mismo=loan_context.get("mismo_payload") or {},
            specialist_findings=state.get("specialist_findings") or {},
            run_id=loan_context.get("run_id"),
        )
    )

    trace = list(state.get("trace_events") or [])
    trace.append(
        _publish_trace_event(
            loan_id,
            "deterministic_rule_gate",
            "COMPLETED",
            {
                "rules_executed": [r["formula_id"] for r in audit_entries],
                "pass_summary": {r["formula_id"]: r["pass_fail"] for r in audit_entries},
            },
        )
    )
    return {
        "rule_audit_log": audit_entries,
        "status": "RULES_EVALUATED",
        "trace_events": trace,
    }


def dossier_assembler_node(state: PreUWGraphState) -> PreUWGraphState:
    """Node 5 (US-12): Compile Readiness Dossier PDF and stage PENDING_REVIEW borrower LOEs."""
    loan_id = state["loan_id"]
    loan_context = dict(state["loan_context"])

    staged_list, dossier_pdf_uri = assemble_dossier_and_stage_conditions(
        loan_id=loan_id,
        loan_context=loan_context,
        rule_audit_log=state.get("rule_audit_log") or [],
    )
    loan_context["dossier_pdf_uri"] = dossier_pdf_uri

    trace = list(state.get("trace_events") or [])
    trace.append(
        _publish_trace_event(
            loan_id,
            "dossier_assembler",
            "DOSSIER_READY",
            {
                "dossier_pdf_uri": dossier_pdf_uri,
                "staged_conditions_count": len([c for c in staged_list if c["status"] == "PENDING_REVIEW"]),
                "staged_codes": [c["condition_code"] for c in staged_list if c["status"] == "PENDING_REVIEW"],
            },
        )
    )
    return {
        "loan_context": loan_context,
        "staged_conditions": staged_list,
        "status": "DOSSIER_READY",
        "trace_events": trace,
    }


def hitl_interrupt_node(state: PreUWGraphState) -> PreUWGraphState:
    """
    Node 6 (US-13 / FR-06 / RSK-02): STRICTLY PURE HITL interrupt node.
    Zero LLM calls, zero DB writes, and zero external side effects before `interrupt()`
    so LangGraph replay on resume is 100% deterministic and zero-token.
    """
    loan_context = state.get("loan_context") or {}
    resume_payload = interrupt(
        {
            "loan_id": state["loan_id"],
            "status": "AWAITING_HITL_REVIEW",
            "staged_conditions_count": len(
                [c for c in (state.get("staged_conditions") or []) if c.get("status") == "PENDING_REVIEW"]
            ),
            "los_state_hash": loan_context.get("los_state_hash"),
            "doc_bundle_sha256": loan_context.get("doc_bundle_sha256"),
        }
    )

    if not isinstance(resume_payload, dict):
        resume_payload = {"action": "DRIFT_CHECK", "resume_reason": str(resume_payload)}

    hitl_state = dict(state.get("hitl_state") or {})
    hitl_state.update(
        {
            "action": str(resume_payload.get("action") or "DRIFT_CHECK"),
            "resume_reason": str(resume_payload.get("resume_reason") or "manual_resume"),
            "approved_by": resume_payload.get("approved_by"),
            "approved_at": resume_payload.get("approved_at"),
            "resumed_at": resume_payload.get("resumed_at") or datetime.now(timezone.utc).isoformat(),
        }
    )
    return {
        "hitl_state": hitl_state,
        "status": "RESUMING_FROM_HITL",
    }


def pre_resume_drift_guard_node(state: PreUWGraphState) -> PreUWGraphState:
    """
    Node 7 (US-13 / FR-06): Compare checkpointed `los_state_hash` + `doc_bundle_sha256`
    against live Postgres state. Compute minimal `dirty_domains` so only impacted specialist
    slices re-run (e.g., FILE-B borrower LOE upload re-runs ONLY `asset`).
    """
    loan_id = state["loan_id"]
    loan_context = dict(state.get("loan_context") or {})
    prev_manifest = state.get("doc_manifest") or []
    prev_doc_keys = {(d["filename"], d["sha256"]) for d in prev_manifest}
    prev_los_hash = loan_context.get("los_state_hash")
    prev_doc_hash = loan_context.get("doc_bundle_sha256")
    prev_mismo = loan_context.get("mismo_payload") or {}

    db = SessionLocal()
    try:
        loan = db.get(Loan, loan_id)
        if not loan:
            raise ValueError(f"Loan not found on resume: {loan_id}")

        # Ensure any newly uploaded documents have OCR spans persisted
        extract_loan_documents(db, loan_id, force=False)

        docs = (
            db.query(LoanDocument)
            .filter(LoanDocument.loan_id == loan_id)
            .order_by(LoanDocument.filename.asc())
            .all()
        )
        curr_manifest = [
            {
                "doc_id": str(d.doc_id),
                "doc_type": d.doc_type,
                "filename": d.filename,
                "sha256": d.sha256,
                "page_count": d.page_count,
                "ocr_status": d.ocr_status,
                "storage_uri": d.storage_uri,
                "borrower_pair_id": d.borrower_pair_id,
            }
            for d in docs
        ]
        curr_los_hash = loan.los_state_hash
        curr_doc_hash = loan.doc_bundle_sha256
        curr_mismo = loan.mismo_payload or {}
    finally:
        db.close()

    dirty_set: set[DomainName] = set()
    new_docs = [d for d in curr_manifest if (d["filename"], d["sha256"]) not in prev_doc_keys]

    if new_docs:
        for nd in new_docs:
            dirty_set.update(_domains_for_document(nd["doc_type"], nd["filename"]))
    elif curr_doc_hash and curr_doc_hash != prev_doc_hash:
        dirty_set.update({"income", "asset", "collateral"})

    los_hash_changed = bool(curr_los_hash and curr_los_hash != prev_los_hash)
    if los_hash_changed:
        dirty_set.update(_domains_for_mismo_diff(prev_mismo, curr_mismo))

    canonical_order: list[DomainName] = ["income", "asset", "collateral"]
    dirty_domains: list[DomainName] = [d for d in canonical_order if d in dirty_set]

    loan_context["los_state_hash"] = curr_los_hash
    loan_context["doc_bundle_sha256"] = curr_doc_hash
    loan_context["mismo_payload"] = curr_mismo

    trace = list(state.get("trace_events") or [])
    trace.append(
        _publish_trace_event(
            loan_id,
            "pre_resume_drift_guard",
            "DRIFT_DETECTED" if dirty_domains else "CLEAN_NO_DRIFT",
            {
                "los_hash_changed": los_hash_changed,
                "new_documents": [d["filename"] for d in new_docs],
                "dirty_domains": dirty_domains,
                "resume_action": (state.get("hitl_state") or {}).get("action"),
            },
        )
    )

    return {
        "loan_context": loan_context,
        "doc_manifest": curr_manifest,
        "dirty_domains": dirty_domains,
        "status": "DELTA_RERUN" if dirty_domains else "DRIFT_CHECK_PASSED",
        "trace_events": trace,
    }


def _route_after_drift_guard(state: PreUWGraphState) -> str:
    if state.get("dirty_domains"):
        return "parallel_specialists"
    action = (state.get("hitl_state") or {}).get("action")
    if action == "COMMIT":
        return "outbox_commit"
    return "hitl_interrupt"


def outbox_commit_node(state: PreUWGraphState) -> PreUWGraphState:
    """Node 8 (US-13 / US-15): Finalize approved commit state after clean drift check."""
    loan_id = state["loan_id"]
    loan_context = state.get("loan_context") or {}
    hitl_state = state.get("hitl_state") or {}
    dark_shadow = bool(loan_context.get("dark_shadow", False))
    final_status = "SHADOW_COMMITTED" if dark_shadow else "COMMITTED"

    db = SessionLocal()
    try:
        loan = db.get(Loan, loan_id)
        if loan:
            loan.status = final_status
        run_id = loan_context.get("run_id")
        if run_id:
            run = db.get(WorkflowRun, uuid.UUID(run_id))
            if run:
                run.status = final_status
                run.completed_at = datetime.now(timezone.utc)
        db.commit()
    finally:
        db.close()

    trace = list(state.get("trace_events") or [])
    trace.append(
        _publish_trace_event(
            loan_id,
            "outbox_commit",
            final_status,
            {
                "approved_by": hitl_state.get("approved_by"),
                "dark_shadow": dark_shadow,
            },
        )
    )
    return {
        "status": final_status,
        "trace_events": trace,
    }


def _route_after_specialists(state: PreUWGraphState) -> str:
    return END if state.get("status") == "AWAITING_LLM_API_KEY" else "deterministic_rule_gate"


def get_compiled_graph():
    global _compiled_graph
    if _compiled_graph is None:
        builder = StateGraph(PreUWGraphState)
        builder.add_node("intake_triage", intake_triage_node)
        builder.add_node("complexity_router", complexity_router_node)
        builder.add_node("escalate_human_uw", escalate_human_uw_node)
        builder.add_node("parallel_specialists", parallel_specialists_node)
        builder.add_node("deterministic_rule_gate", deterministic_rule_gate_node)
        builder.add_node("dossier_assembler", dossier_assembler_node)
        builder.add_node("hitl_interrupt", hitl_interrupt_node)
        builder.add_node("pre_resume_drift_guard", pre_resume_drift_guard_node)
        builder.add_node("outbox_commit", outbox_commit_node)

        builder.add_edge(START, "intake_triage")
        builder.add_edge("intake_triage", "complexity_router")
        builder.add_conditional_edges(
            "complexity_router",
            _route_by_complexity,
            {
                "escalate_human_uw": "escalate_human_uw",
                "parallel_specialists": "parallel_specialists",
            },
        )
        builder.add_edge("escalate_human_uw", END)
        builder.add_conditional_edges(
            "parallel_specialists",
            _route_after_specialists,
            {
                "deterministic_rule_gate": "deterministic_rule_gate",
                END: END,
            },
        )
        builder.add_edge("deterministic_rule_gate", "dossier_assembler")
        builder.add_edge("dossier_assembler", "hitl_interrupt")
        builder.add_edge("hitl_interrupt", "pre_resume_drift_guard")
        builder.add_conditional_edges(
            "pre_resume_drift_guard",
            _route_after_drift_guard,
            {
                "parallel_specialists": "parallel_specialists",
                "outbox_commit": "outbox_commit",
                "hitl_interrupt": "hitl_interrupt",
            },
        )
        builder.add_edge("outbox_commit", END)

        _compiled_graph = builder.compile(checkpointer=_get_checkpointer())
    return _compiled_graph


def _format_state_response(loan_id: str, vals: dict[str, Any], next_nodes: list[str] | None = None) -> dict[str, Any]:
    loan_ctx = vals.get("loan_context") or {}
    return {
        "loan_id": loan_id,
        "thread_id": loan_id,
        "next_nodes": next_nodes if next_nodes is not None else [],
        "complexity_tier": loan_ctx.get("complexity_tier"),
        "classification_source": loan_ctx.get("classification_source"),
        "tier_reasons": loan_ctx.get("tier_reasons", []),
        "status": vals.get("status"),
        "doc_count": len(vals.get("doc_manifest") or []),
        "dirty_domains": vals.get("dirty_domains") or [],
        "hitl_state": vals.get("hitl_state") or {},
        "retry_budget": vals.get("retry_budget") or {},
        "specialist_findings": vals.get("specialist_findings") or {},
        "rule_audit_log": vals.get("rule_audit_log") or [],
        "staged_conditions": vals.get("staged_conditions") or [],
        "dossier_pdf_uri": loan_ctx.get("dossier_pdf_uri"),
        "escalation": vals.get("escalation"),
        "trace_events": vals.get("trace_events") or [],
    }


def is_paused_at_hitl(loan_id: str) -> bool:
    """Return True if loan_id has an active PostgresSaver checkpoint paused at hitl_interrupt."""
    graph = get_compiled_graph()
    config = {"configurable": {"thread_id": loan_id}}
    snapshot = graph.get_state(config)
    if not snapshot or not snapshot.values or "hitl_interrupt" not in list(snapshot.next):
        return False

    # Verify the checkpoint belongs to a live WorkflowRun (handles test/demo DB resets cleanly)
    run_id = (snapshot.values.get("loan_context") or {}).get("run_id")
    if not run_id:
        return False
    db = SessionLocal()
    try:
        return db.get(WorkflowRun, uuid.UUID(run_id)) is not None
    except Exception:
        return False
    finally:
        db.close()


def resume_workflow_for_loan(
    loan_id: str,
    action: str = "DRIFT_CHECK",
    resume_reason: str = "manual_resume",
    approved_by: str | None = None,
) -> dict[str, Any]:
    graph = get_compiled_graph()
    config = {"configurable": {"thread_id": loan_id}}
    payload = {
        "action": action,
        "resume_reason": resume_reason,
        "approved_by": approved_by,
        "approved_at": datetime.now(timezone.utc).isoformat() if action == "COMMIT" else None,
        "resumed_at": datetime.now(timezone.utc).isoformat(),
    }
    graph.invoke(Command(resume=payload), config=config)
    snapshot = graph.get_state(config)
    return _format_state_response(loan_id, snapshot.values, list(snapshot.next))


def run_workflow_for_loan(loan_id: str, force_restart: bool = False) -> dict[str, Any]:
    if not force_restart and is_paused_at_hitl(loan_id):
        return resume_workflow_for_loan(
            loan_id=loan_id,
            action="DRIFT_CHECK",
            resume_reason="webhook_update",
        )

    graph = get_compiled_graph()
    config = {"configurable": {"thread_id": loan_id}}
    graph.invoke({"loan_id": loan_id}, config=config)
    snapshot = graph.get_state(config)
    return _format_state_response(loan_id, snapshot.values, list(snapshot.next))


def run_workflow_for_loan_background(loan_id: str) -> None:
    """Safe FastAPI background runner that surfaces unexpected failures in DB and SSE trace."""
    try:
        run_workflow_for_loan(loan_id)
    except Exception as exc:
        logger.exception("Background workflow failed for %s: %s", loan_id, exc)
        db = SessionLocal()
        try:
            loan = db.get(Loan, loan_id)
            if loan:
                loan.status = "FAILED"
            latest_run = (
                db.query(WorkflowRun)
                .filter(WorkflowRun.loan_id == loan_id)
                .order_by(WorkflowRun.started_at.desc())
                .first()
            )
            if latest_run and latest_run.status == "RUNNING":
                latest_run.status = "FAILED"
                latest_run.completed_at = datetime.now(timezone.utc)
            db.commit()
        finally:
            db.close()
        _publish_trace_event(
            loan_id,
            "workflow_error",
            "FAILED",
            {"error": str(exc)},
        )


def get_workflow_checkpoint(loan_id: str) -> dict[str, Any] | None:
    graph = get_compiled_graph()
    config = {"configurable": {"thread_id": loan_id}}
    snapshot = graph.get_state(config)
    if not snapshot or not snapshot.values:
        return None
    return _format_state_response(loan_id, snapshot.values, list(snapshot.next))
