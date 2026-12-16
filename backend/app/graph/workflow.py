import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import json
import logging
from typing import Any
import uuid

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from psycopg_pool import ConnectionPool
import redis

from app.config import settings
from app.db.models import Loan, LoanDocument, OcrSpan, SystemConfig, WorkflowRun
from app.db.session import SessionLocal
from app.graph.agents import run_parallel_specialists
from app.graph.rule_gate import assemble_dossier_and_stage_conditions, execute_deterministic_rule_gate
from app.graph.state import PreUWGraphState
from app.llm.client import call_gemini_json, is_llm_configured
from app.ocr.extractor import extract_loan_documents

logger = logging.getLogger(__name__)

RULE_PKG_VER = "fnma-2026.1"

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
        "dirty_domains": state.get("dirty_domains") or ["income", "asset", "collateral"],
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
        builder.add_edge("dossier_assembler", END)

        _compiled_graph = builder.compile(checkpointer=_get_checkpointer())
    return _compiled_graph


def run_workflow_for_loan(loan_id: str) -> dict[str, Any]:
    graph = get_compiled_graph()
    config = {"configurable": {"thread_id": loan_id}}
    result = graph.invoke({"loan_id": loan_id}, config=config)
    return {
        "loan_id": loan_id,
        "thread_id": loan_id,
        "complexity_tier": (result.get("loan_context") or {}).get("complexity_tier"),
        "classification_source": (result.get("loan_context") or {}).get("classification_source"),
        "tier_reasons": (result.get("loan_context") or {}).get("tier_reasons", []),
        "status": result.get("status"),
        "doc_count": len(result.get("doc_manifest") or []),
        "retry_budget": result.get("retry_budget") or {},
        "specialist_findings": result.get("specialist_findings") or {},
        "rule_audit_log": result.get("rule_audit_log") or [],
        "staged_conditions": result.get("staged_conditions") or [],
        "dossier_pdf_uri": (result.get("loan_context") or {}).get("dossier_pdf_uri"),
        "escalation": result.get("escalation"),
        "trace_events": result.get("trace_events") or [],
    }


def get_workflow_checkpoint(loan_id: str) -> dict[str, Any] | None:
    graph = get_compiled_graph()
    config = {"configurable": {"thread_id": loan_id}}
    snapshot = graph.get_state(config)
    if not snapshot or not snapshot.values:
        return None
    vals = snapshot.values
    return {
        "loan_id": loan_id,
        "thread_id": loan_id,
        "next_nodes": list(snapshot.next),
        "status": vals.get("status"),
        "complexity_tier": (vals.get("loan_context") or {}).get("complexity_tier"),
        "classification_source": (vals.get("loan_context") or {}).get("classification_source"),
        "doc_count": len(vals.get("doc_manifest") or []),
        "retry_budget": vals.get("retry_budget") or {},
        "specialist_findings": vals.get("specialist_findings") or {},
        "rule_audit_log": vals.get("rule_audit_log") or [],
        "staged_conditions": vals.get("staged_conditions") or [],
        "dossier_pdf_uri": (vals.get("loan_context") or {}).get("dossier_pdf_uri"),
        "escalation": vals.get("escalation"),
        "trace_events": vals.get("trace_events") or [],
    }
