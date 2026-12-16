from datetime import datetime, timezone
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
from app.graph.state import PreUWGraphState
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


def intake_triage_node(state: PreUWGraphState) -> PreUWGraphState:
    """Node 1: Load loan + documents from Postgres, ensure OCR is complete, build doc_manifest."""
    loan_id = state["loan_id"]
    db = SessionLocal()
    try:
        loan = db.get(Loan, loan_id)
        if not loan:
            raise ValueError(f"Loan not found: {loan_id}")

        # Ensure any PENDING documents have OCR extracted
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
    Node 2: Deterministic Complexity Tiering (FR-02).
    - Tier 3: 1120-S / 1065 K-1s, complex trusts, or >=25% self-employed -> immediate human escalation.
    - Tier 2: Skewed/degraded scan (NEEDS_VISION_OCR), Schedule E, bonus/OT, or large deposit / ACH indicators.
    - Tier 1: Clean W-2 salaried with native OCR.
    """
    loan_id = state["loan_id"]
    loan_context = dict(state["loan_context"])
    manifest = state.get("doc_manifest") or []
    mismo = loan_context.get("mismo_payload") or {}

    tier = 1
    reasons: list[str] = []

    doc_types = {d["doc_type"] for d in manifest}
    ocr_statuses = {d["ocr_status"] for d in manifest}

    db = SessionLocal()
    try:
        spans = (
            db.query(OcrSpan)
            .join(LoanDocument, OcrSpan.doc_id == LoanDocument.doc_id)
            .filter(LoanDocument.loan_id == loan_id)
            .all()
        )
        full_text_lower = " ".join(s.raw_text.lower() for s in spans if not s.is_injection_stripped)
        numeric_values = [float(s.normalized_numeric) for s in spans if s.normalized_numeric is not None]

        # Tier 3 triggers (immediate human escalation, 0 math)
        if (
            "K1_1120S" in doc_types
            or "K1_1065" in doc_types
            or "schedule k-1" in full_text_lower
            or "form 1120-s" in full_text_lower
            or "form 1065" in full_text_lower
            or float(mismo.get("self_employed_pct") or 0) >= 25.0
        ):
            tier = 3
            reasons.append("Multi-entity 1120-S / 1065 Schedule K-1 or >=25% self-employment detected")
        else:
            # Tier 2 triggers
            if "NEEDS_VISION_OCR" in ocr_statuses:
                tier = 2
                reasons.append("Image-only / degraded scan requires Vision OCR & Attempt-2 guard")
            if "schedule e" in full_text_lower or "bonus" in full_text_lower or "overtime" in full_text_lower:
                tier = 2
                reasons.append("Variable income (bonus/overtime) or Schedule E detected")
            if "apex auto" in full_text_lower or "mobile check deposit" in full_text_lower or "gift" in full_text_lower:
                tier = 2
                reasons.append("Large unsourced deposit or recurring ACH review indicator detected")

            stated_inc = float(mismo.get("stated_base_monthly_income") or 0)
            if stated_inc > 0 and any(5000.0 <= v <= 10000.0 and v > (stated_inc * 0.50) for v in numeric_values):
                # Check bank statement spans specifically for large deposits
                bank_doc_ids = {d["doc_id"] for d in manifest if d["doc_type"] == "BANK_STATEMENT"}
                if bank_doc_ids:
                    for s in spans:
                        if str(s.doc_id) in bank_doc_ids and s.normalized_numeric is not None:
                            val = float(s.normalized_numeric)
                            if (stated_inc * 0.50) < val < 50000.0 and "deposit" in s.raw_text.lower():
                                tier = 2
                                reasons.append("Bank statement deposit exceeds 50% monthly income threshold")
                                break

            if tier == 1:
                reasons.append("Clean W-2 salaried borrower with native OCR spans")

        loan = db.get(Loan, loan_id)
        if loan:
            loan.complexity_tier = tier
            db.commit()
    finally:
        db.close()

    loan_context["complexity_tier"] = tier
    loan_context["tier_reasons"] = reasons

    trace = list(state.get("trace_events") or [])
    trace.append(
        _publish_trace_event(
            loan_id,
            "complexity_router",
            "COMPLETED",
            {"complexity_tier": tier, "reasons": reasons},
        )
    )
    return {
        "loan_context": loan_context,
        "trace_events": trace,
    }


def _route_by_complexity(state: PreUWGraphState) -> str:
    tier = int((state.get("loan_context") or {}).get("complexity_tier") or 1)
    return "escalate_human_uw" if tier >= 3 else "prepare_specialist_fanout"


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


def prepare_specialist_fanout_node(state: PreUWGraphState) -> PreUWGraphState:
    """Tier 1/2 staging node (will fan out to Income, Asset, and Collateral specialists in US-11)."""
    loan_id = state["loan_id"]
    loan_context = state["loan_context"]

    db = SessionLocal()
    try:
        loan = db.get(Loan, loan_id)
        if loan:
            loan.status = "READY_FOR_SPECIALISTS"
        run_id = loan_context.get("run_id")
        if run_id:
            run = db.get(WorkflowRun, uuid.UUID(run_id))
            if run:
                run.status = "READY_FOR_SPECIALISTS"
        db.commit()
    finally:
        db.close()

    trace = list(state.get("trace_events") or [])
    trace.append(
        _publish_trace_event(
            loan_id,
            "prepare_specialist_fanout",
            "READY_FOR_SPECIALISTS",
            {"dirty_domains": ["income", "asset", "collateral"]},
        )
    )
    return {
        "dirty_domains": ["income", "asset", "collateral"],
        "status": "READY_FOR_SPECIALISTS",
        "trace_events": trace,
    }


def get_compiled_graph():
    global _compiled_graph
    if _compiled_graph is None:
        builder = StateGraph(PreUWGraphState)
        builder.add_node("intake_triage", intake_triage_node)
        builder.add_node("complexity_router", complexity_router_node)
        builder.add_node("escalate_human_uw", escalate_human_uw_node)
        builder.add_node("prepare_specialist_fanout", prepare_specialist_fanout_node)

        builder.add_edge(START, "intake_triage")
        builder.add_edge("intake_triage", "complexity_router")
        builder.add_conditional_edges(
            "complexity_router",
            _route_by_complexity,
            {
                "escalate_human_uw": "escalate_human_uw",
                "prepare_specialist_fanout": "prepare_specialist_fanout",
            },
        )
        builder.add_edge("escalate_human_uw", END)
        builder.add_edge("prepare_specialist_fanout", END)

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
        "tier_reasons": (result.get("loan_context") or {}).get("tier_reasons", []),
        "status": result.get("status"),
        "doc_count": len(result.get("doc_manifest") or []),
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
        "doc_count": len(vals.get("doc_manifest") or []),
        "escalation": vals.get("escalation"),
        "trace_events": vals.get("trace_events") or [],
    }
