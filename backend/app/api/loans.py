import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
from typing import Any, Literal
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
import redis.asyncio as aioredis
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    HumanOverride,
    Loan,
    LoanDocument,
    OcrSpan,
    RuleAuditLog,
    SpecialistFinding,
    StagedCondition,
    SystemConfig,
    TransactionalOutbox,
    WorkflowRun,
)
from app.db.session import get_db
from app.graph.rule_gate import (
    RULE_PKG_VER,
    STORAGE_DIR,
    assemble_dossier_and_stage_conditions,
    execute_deterministic_rule_gate,
)
from app.graph.workflow import (
    get_workflow_checkpoint,
    is_paused_at_hitl,
    resume_workflow_for_loan,
)
from app.ocr.extractor import normalize_numeric

router = APIRouter(prefix="/api/loans", tags=["loans"])

OverrideReasonCode = Literal[
    "OCR_MISREAD",
    "POLICY_EXCEPTION",
    "STALE_DOC",
    "BORROWER_PAIR_SPLIT",
]


class InspectFindingRequest(BaseModel):
    actor_id: str = Field(default="underwriter_01", min_length=1)


class OverrideFindingRequest(BaseModel):
    finding_id: str
    new_value: str = Field(..., min_length=1)
    reason_code: OverrideReasonCode
    actor_id: str = Field(default="underwriter_01", min_length=1)
    notes: str | None = None


class CommitLoanRequest(BaseModel):
    actor_id: str = Field(default="underwriter_01", min_length=1)
    notes: str | None = None


def _is_dark_shadow_enabled(db: Session) -> bool:
    row = db.get(SystemConfig, "dark_shadow_mode")
    if not row or not isinstance(row.config_value, dict):
        return False
    return bool(row.config_value.get("enabled", False))


def _compute_commit_lock(findings: list[SpecialistFinding]) -> dict[str, Any]:
    uninspected = [
        {
            "finding_id": str(f.finding_id),
            "domain": f.domain,
            "field_name": f.field_name,
            "extracted_value": f.extracted_value,
            "attempt_num": f.attempt_num,
            "confidence": f.confidence,
        }
        for f in findings
        if f.requires_forced_inspection and f.inspected_at is None
    ]
    return {
        "locked": len(uninspected) > 0,
        "uninspected_count": len(uninspected),
        "uninspected_findings": uninspected,
    }


@router.get("")
def list_loans(db: Session = Depends(get_db)) -> dict[str, Any]:
    loans = db.query(Loan).order_by(Loan.updated_at.desc()).all()
    items = []
    for loan in loans:
        findings = (
            db.query(SpecialistFinding)
            .filter(SpecialistFinding.loan_id == loan.loan_id)
            .all()
        )
        commit_lock = _compute_commit_lock(findings)
        latest_run = (
            db.query(WorkflowRun)
            .filter(WorkflowRun.loan_id == loan.loan_id)
            .order_by(WorkflowRun.started_at.desc())
            .first()
        )
        pending_conditions = (
            db.query(StagedCondition)
            .filter(
                StagedCondition.loan_id == loan.loan_id,
                StagedCondition.status == "PENDING_REVIEW",
            )
            .count()
        )
        mismo = loan.mismo_payload or {}
        items.append(
            {
                "loan_id": loan.loan_id,
                "borrower_full_name": mismo.get("borrower_full_name", "Unknown Borrower"),
                "borrower_pair_id": loan.borrower_pair_id,
                "loan_amount": mismo.get("loan_amount"),
                "complexity_tier": loan.complexity_tier,
                "status": loan.status,
                "dark_shadow": bool(latest_run.dark_shadow) if latest_run else False,
                "commit_locked": commit_lock["locked"],
                "uninspected_count": commit_lock["uninspected_count"],
                "pending_conditions_count": pending_conditions,
                "tokens_in": latest_run.tokens_in if latest_run else 0,
                "tokens_out": latest_run.tokens_out if latest_run else 0,
                "cost_usd": float(latest_run.cost_usd) if latest_run and latest_run.cost_usd is not None else 0.0,
                "model_snapshot_id": latest_run.model_snapshot_id if latest_run else settings.llm_fast_model_snapshot,
                "updated_at": loan.updated_at.isoformat() if loan.updated_at else None,
            }
        )
    return {"count": len(items), "loans": items}


@router.get("/{loan_id}/dossier")
def get_loan_dossier(loan_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    loan = db.get(Loan, loan_id)
    if not loan:
        raise HTTPException(status_code=404, detail=f"Loan not found: {loan_id}")

    docs = (
        db.query(LoanDocument)
        .filter(LoanDocument.loan_id == loan_id)
        .order_by(LoanDocument.filename.asc())
        .all()
    )
    doc_by_id = {d.doc_id: d for d in docs}

    findings = (
        db.query(SpecialistFinding)
        .filter(SpecialistFinding.loan_id == loan_id)
        .order_by(SpecialistFinding.domain.asc(), SpecialistFinding.field_name.asc())
        .all()
    )

    span_ids = [f.ocr_span_id for f in findings if f.ocr_span_id is not None]
    spans_by_id: dict[uuid.UUID, OcrSpan] = {}
    if span_ids:
        for s in db.query(OcrSpan).filter(OcrSpan.span_id.in_(span_ids)).all():
            spans_by_id[s.span_id] = s

    overrides = (
        db.query(HumanOverride)
        .filter(HumanOverride.loan_id == loan_id)
        .order_by(HumanOverride.created_at.desc())
        .all()
    )
    overrides_by_finding: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for ov in overrides:
        overrides_by_finding.setdefault(ov.finding_id, []).append(
            {
                "override_id": str(ov.override_id),
                "actor_id": ov.actor_id,
                "old_value": ov.old_value,
                "new_value": ov.new_value,
                "reason_code": ov.reason_code,
                "notes": ov.notes,
                "created_at": ov.created_at.isoformat() if ov.created_at else None,
            }
        )

    findings_out = []
    for f in findings:
        span = spans_by_id.get(f.ocr_span_id) if f.ocr_span_id else None
        doc = doc_by_id.get(span.doc_id) if span else None
        findings_out.append(
            {
                "finding_id": str(f.finding_id),
                "borrower_pair_id": f.borrower_pair_id,
                "domain": f.domain,
                "field_name": f.field_name,
                "extracted_value": f.extracted_value,
                "ocr_span_id": str(f.ocr_span_id) if f.ocr_span_id else None,
                "ocr_raw_text": span.raw_text if span else None,
                "doc_id": str(doc.doc_id) if doc else None,
                "filename": doc.filename if doc else None,
                "page_num": f.page_num or (span.page_num if span else 1),
                "bbox": f.bbox,
                "confidence": f.confidence,
                "attempt_num": f.attempt_num,
                "requires_forced_inspection": f.requires_forced_inspection,
                "inspected_at": f.inspected_at.isoformat() if f.inspected_at else None,
                "inspected_by": f.inspected_by,
                "overrides": overrides_by_finding.get(f.finding_id, []),
            }
        )

    rules = (
        db.query(RuleAuditLog)
        .filter(RuleAuditLog.loan_id == loan_id)
        .order_by(RuleAuditLog.executed_at.desc())
        .all()
    )
    # Keep latest run's rule logs first while preserving full audit log history
    rules_out = [
        {
            "audit_id": str(r.audit_id),
            "run_id": str(r.run_id) if r.run_id else None,
            "formula_id": r.formula_id,
            "rule_pkg_ver": r.rule_pkg_ver,
            "inputs": r.inputs,
            "outputs": r.outputs,
            "pass_fail": r.pass_fail,
            "ecoa_rule_code": r.ecoa_rule_code,
            "executed_at": r.executed_at.isoformat() if r.executed_at else None,
        }
        for r in rules
    ]

    conditions = (
        db.query(StagedCondition)
        .filter(StagedCondition.loan_id == loan_id)
        .order_by(StagedCondition.created_at.asc())
        .all()
    )
    conditions_out = [
        {
            "condition_id": str(c.condition_id),
            "condition_code": c.condition_code,
            "title": c.title,
            "draft_loe_text": c.draft_loe_text,
            "ecoa_rule_code": c.ecoa_rule_code,
            "status": c.status,
            "cleared_by_doc_id": str(c.cleared_by_doc_id) if c.cleared_by_doc_id else None,
            "created_at": c.created_at.isoformat() if c.created_at else None,
            "updated_at": c.updated_at.isoformat() if c.updated_at else None,
        }
        for c in conditions
    ]

    outbox_rows = (
        db.query(TransactionalOutbox)
        .filter(TransactionalOutbox.loan_id == loan_id)
        .order_by(TransactionalOutbox.created_at.desc())
        .all()
    )
    outbox_out = [
        {
            "outbox_id": str(o.outbox_id),
            "idempotency_key": o.idempotency_key,
            "event_type": o.event_type,
            "status": o.status,
            "attempt_count": o.attempt_count,
            "last_http_status": o.last_http_status,
            "created_at": o.created_at.isoformat() if o.created_at else None,
        }
        for o in outbox_rows
    ]

    latest_run = (
        db.query(WorkflowRun)
        .filter(WorkflowRun.loan_id == loan_id)
        .order_by(WorkflowRun.started_at.desc())
        .first()
    )

    ckpt = get_workflow_checkpoint(loan_id)
    dossier_pdf = STORAGE_DIR / loan_id / f"Readiness_Dossier_{loan_id}.pdf"

    return {
        "loan_context": {
            "loan_id": loan.loan_id,
            "borrower_pair_id": loan.borrower_pair_id,
            "mismo_payload": loan.mismo_payload or {},
            "los_state_hash": loan.los_state_hash,
            "doc_bundle_sha256": loan.doc_bundle_sha256,
            "complexity_tier": loan.complexity_tier,
            "status": loan.status,
            "rule_pkg_ver": RULE_PKG_VER,
            "dossier_pdf_available": dossier_pdf.exists(),
            "dossier_pdf_url": f"/api/loans/{loan_id}/dossier/pdf" if dossier_pdf.exists() else None,
        },
        "documents": [
            {
                "doc_id": str(d.doc_id),
                "doc_type": d.doc_type,
                "filename": d.filename,
                "sha256": d.sha256,
                "page_count": d.page_count,
                "ocr_status": d.ocr_status,
                "pdf_url": f"/api/loans/{loan_id}/documents/{d.doc_id}/pdf",
            }
            for d in docs
        ],
        "specialist_findings": findings_out,
        "rule_audit_log": rules_out,
        "staged_conditions": conditions_out,
        "commit_lock": _compute_commit_lock(findings),
        "outbox_events": outbox_out,
        "telemetry": {
            "run_id": str(latest_run.run_id) if latest_run else None,
            "model_snapshot_id": latest_run.model_snapshot_id if latest_run else settings.llm_fast_model_snapshot,
            "rule_pkg_ver": latest_run.rule_pkg_ver if latest_run else RULE_PKG_VER,
            "dark_shadow": bool(latest_run.dark_shadow) if latest_run else False,
            "tokens_in": latest_run.tokens_in if latest_run else 0,
            "tokens_out": latest_run.tokens_out if latest_run else 0,
            "cost_usd": float(latest_run.cost_usd) if latest_run and latest_run.cost_usd is not None else 0.0,
            "python_math_cost_usd": 0.0,
        },
        "workflow_state": {
            "next_nodes": ckpt.get("next_nodes", []) if ckpt else [],
            "classification_source": ckpt.get("classification_source") if ckpt else None,
            "tier_reasons": ckpt.get("tier_reasons", []) if ckpt else [],
            "escalation": ckpt.get("escalation") if ckpt else None,
            "trace_events": ckpt.get("trace_events", []) if ckpt else [],
        },
    }


@router.get("/{loan_id}/documents/{doc_id}/pdf")
def stream_document_pdf(loan_id: str, doc_id: str, db: Session = Depends(get_db)):
    try:
        parsed_doc_id = uuid.UUID(doc_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid doc_id UUID") from exc

    doc = (
        db.query(LoanDocument)
        .filter(LoanDocument.loan_id == loan_id, LoanDocument.doc_id == parsed_doc_id)
        .first()
    )
    if not doc:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")

    pdf_path = Path(doc.storage_uri)
    if not pdf_path.exists():
        raise HTTPException(status_code=404, detail=f"PDF binary missing on disk: {doc.filename}")

    return FileResponse(
        path=str(pdf_path),
        media_type="application/pdf",
        filename=doc.filename,
        headers={"Content-Disposition": f'inline; filename="{doc.filename}"'},
    )


@router.get("/{loan_id}/dossier/pdf")
def download_dossier_pdf(loan_id: str):
    pdf_path = STORAGE_DIR / loan_id / f"Readiness_Dossier_{loan_id}.pdf"
    if not pdf_path.exists():
        raise HTTPException(status_code=404, detail=f"Readiness Dossier PDF not generated yet for {loan_id}")
    return FileResponse(
        path=str(pdf_path),
        media_type="application/pdf",
        filename=pdf_path.name,
    )


@router.get("/{loan_id}/stream")
async def stream_loan_events(loan_id: str, request: Request, once: bool = False):
    """
    Server-Sent Events (SSE) stream emitting real-time LangGraph node transitions,
    cost updates, and interrupt/resume events via Redis pub/sub.
    """

    async def event_generator():
        ckpt = get_workflow_checkpoint(loan_id)
        snapshot_payload = {
            "event_type": "snapshot",
            "loan_id": loan_id,
            "status": ckpt.get("status") if ckpt else "UNKNOWN",
            "next_nodes": ckpt.get("next_nodes", []) if ckpt else [],
            "trace_events": ckpt.get("trace_events", []) if ckpt else [],
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        yield f"event: snapshot\ndata: {json.dumps(snapshot_payload)}\n\n"
        if once:
            return

        r = aioredis.from_url(settings.redis_url, decode_responses=True)
        pubsub = r.pubsub()
        await pubsub.subscribe(f"loan_events:{loan_id}")
        try:
            while True:
                if await request.is_disconnected():
                    break
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                if msg and msg.get("data"):
                    yield f"event: trace\ndata: {msg['data']}\n\n"
                else:
                    yield ": keep-alive\n\n"
                    await asyncio.sleep(0.5)
        finally:
            await pubsub.unsubscribe(f"loan_events:{loan_id}")
            await pubsub.close()
            await r.close()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/{loan_id}/findings/{finding_id}/inspect")
def inspect_finding(
    loan_id: str,
    finding_id: str,
    req: InspectFindingRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        parsed_fid = uuid.UUID(finding_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid finding_id UUID") from exc

    finding = (
        db.query(SpecialistFinding)
        .filter(SpecialistFinding.loan_id == loan_id, SpecialistFinding.finding_id == parsed_fid)
        .first()
    )
    if not finding:
        raise HTTPException(status_code=404, detail=f"Finding not found: {finding_id}")

    now = datetime.now(timezone.utc)
    finding.inspected_at = now
    finding.inspected_by = req.actor_id
    db.commit()

    all_findings = db.query(SpecialistFinding).filter(SpecialistFinding.loan_id == loan_id).all()
    return {
        "finding_id": str(finding.finding_id),
        "loan_id": loan_id,
        "inspected_at": now.isoformat(),
        "inspected_by": req.actor_id,
        "commit_lock": _compute_commit_lock(all_findings),
    }


@router.post("/{loan_id}/override")
async def override_finding(
    loan_id: str,
    req: OverrideFindingRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    loan = db.get(Loan, loan_id)
    if not loan:
        raise HTTPException(status_code=404, detail=f"Loan not found: {loan_id}")

    try:
        parsed_fid = uuid.UUID(req.finding_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid finding_id UUID") from exc

    finding = (
        db.query(SpecialistFinding)
        .filter(SpecialistFinding.loan_id == loan_id, SpecialistFinding.finding_id == parsed_fid)
        .first()
    )
    if not finding:
        raise HTTPException(status_code=404, detail=f"Finding not found: {req.finding_id}")

    old_value = finding.extracted_value
    override_row = HumanOverride(
        override_id=uuid.uuid4(),
        finding_id=finding.finding_id,
        loan_id=loan_id,
        actor_id=req.actor_id,
        old_value=old_value,
        new_value=req.new_value,
        reason_code=req.reason_code,
        notes=req.notes,
    )
    db.add(override_row)
    finding.extracted_value = req.new_value
    if finding.requires_forced_inspection and finding.inspected_at is None:
        finding.inspected_at = datetime.now(timezone.utc)
        finding.inspected_by = req.actor_id
    db.commit()

    # If the overridden value is numeric in income/asset, re-run deterministic rule gate
    recalculated_rules: list[dict[str, Any]] = []
    if finding.domain in ("income", "asset") and normalize_numeric(req.new_value) is not None:
        all_findings = db.query(SpecialistFinding).filter(SpecialistFinding.loan_id == loan_id).all()
        ckpt = get_workflow_checkpoint(loan_id) or {}
        bp_id = loan.borrower_pair_id
        existing_sf = ckpt.get("specialist_findings") or {}
        bp_slice = dict(existing_sf.get(bp_id) or {})

        for dom in ("income", "asset", "collateral"):
            dom_rows = [f for f in all_findings if f.domain == dom]
            dom_dict = dict(bp_slice.get(dom) or {})
            dom_dict["findings"] = [
                {"field_name": r.field_name, "extracted_value": r.extracted_value} for r in dom_rows
            ]
            bp_slice[dom] = dom_dict

        latest_run = (
            db.query(WorkflowRun)
            .filter(WorkflowRun.loan_id == loan_id)
            .order_by(WorkflowRun.started_at.desc())
            .first()
        )
        run_id_str = str(latest_run.run_id) if latest_run else None
        recalculated_rules = await execute_deterministic_rule_gate(
            loan_id=loan_id,
            borrower_pair_id=bp_id,
            mismo=loan.mismo_payload or {},
            specialist_findings={bp_id: bp_slice},
            run_id=run_id_str,
        )
        assemble_dossier_and_stage_conditions(
            loan_id=loan_id,
            loan_context={
                "run_id": run_id_str,
                "complexity_tier": loan.complexity_tier,
                "mismo_payload": loan.mismo_payload or {},
            },
            rule_audit_log=recalculated_rules,
        )

    return {
        "override_id": str(override_row.override_id),
        "loan_id": loan_id,
        "finding_id": str(finding.finding_id),
        "old_value": old_value,
        "new_value": req.new_value,
        "reason_code": req.reason_code,
        "actor_id": req.actor_id,
        "rules_recalculated": len(recalculated_rules) > 0,
        "rule_audit_log": recalculated_rules,
    }


@router.post("/{loan_id}/commit")
def commit_loan_to_los(
    loan_id: str,
    req: CommitLoanRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    US-14 / GR-04 / GR-05: Human supervisory commit.
    - Rejects HTTP 422 if ANY finding has requires_forced_inspection=True and inspected_at=None.
    - Respects Dark Shadow Mode (0 outbox writes when enabled).
    - Writes atomically to `transactional_outbox` with composite idempotency key (0 duplicates).
    """
    loan = db.get(Loan, loan_id)
    if not loan:
        raise HTTPException(status_code=404, detail=f"Loan not found: {loan_id}")

    findings = db.query(SpecialistFinding).filter(SpecialistFinding.loan_id == loan_id).all()
    commit_lock = _compute_commit_lock(findings)
    if commit_lock["locked"]:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "error": "FORCED_INSPECTION_REQUIRED",
                "message": (
                    f"Commit blocked: {commit_lock['uninspected_count']} flagged Attempt-2 or low-confidence "
                    "finding(s) must be visually inspected before committing to LOS."
                ),
                "uninspected_findings": commit_lock["uninspected_findings"],
            },
        )

    dark_shadow = _is_dark_shadow_enabled(db)
    bundle_hash = loan.doc_bundle_sha256 or "no-bundle"
    idempotency_key = f"{loan_id}:{bundle_hash}:{RULE_PKG_VER}:commit_dossier"

    pending_conditions = (
        db.query(StagedCondition)
        .filter(StagedCondition.loan_id == loan_id, StagedCondition.status == "PENDING_REVIEW")
        .all()
    )
    for cond in pending_conditions:
        cond.status = "APPROVED_STAGED"

    outbox_id = None
    duplicate_commit = False

    if dark_shadow:
        loan.status = "SHADOW_COMMITTED"
    else:
        existing_outbox = (
            db.query(TransactionalOutbox)
            .filter(TransactionalOutbox.idempotency_key == idempotency_key)
            .first()
        )
        if existing_outbox:
            outbox_id = str(existing_outbox.outbox_id)
            duplicate_commit = True
        else:
            dossier_pdf = STORAGE_DIR / loan_id / f"Readiness_Dossier_{loan_id}.pdf"
            payload = {
                "loan_id": loan_id,
                "approved_by": req.actor_id,
                "notes": req.notes,
                "rule_pkg_ver": RULE_PKG_VER,
                "doc_bundle_sha256": bundle_hash,
                "dossier_pdf_uri": str(dossier_pdf) if dossier_pdf.exists() else None,
                "approved_conditions": [
                    {
                        "condition_code": c.condition_code,
                        "title": c.title,
                        "draft_loe_text": c.draft_loe_text,
                        "ecoa_rule_code": c.ecoa_rule_code,
                    }
                    for c in pending_conditions
                ],
                "committed_at": datetime.now(timezone.utc).isoformat(),
            }
            outbox = TransactionalOutbox(
                outbox_id=uuid.uuid4(),
                idempotency_key=idempotency_key,
                loan_id=loan_id,
                event_type="dossier.attach_pdf",
                payload=payload,
                status="PENDING",
                attempt_count=0,
            )
            db.add(outbox)
            outbox_id = str(outbox.outbox_id)
        loan.status = "COMMITTED"

    db.commit()

    # If paused in LangGraph hitl_interrupt, cleanly advance graph to outbox_commit -> END
    if is_paused_at_hitl(loan_id):
        resume_workflow_for_loan(
            loan_id=loan_id,
            action="COMMIT",
            resume_reason="human_underwriter_commit",
            approved_by=req.actor_id,
        )

    return {
        "committed": True,
        "loan_id": loan_id,
        "status": "SHADOW_COMMITTED" if dark_shadow else "COMMITTED",
        "dark_shadow": dark_shadow,
        "idempotency_key": idempotency_key,
        "outbox_id": outbox_id,
        "duplicate_commit": duplicate_commit,
        "approved_conditions_count": len(pending_conditions),
        "approved_by": req.actor_id,
    }
