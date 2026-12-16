import asyncio
from decimal import Decimal
import json
import logging
from pathlib import Path
from typing import Any
import uuid

import fitz
from pydantic import BaseModel, Field, ValidationError

from app.config import settings
from app.db.models import LoanDocument, OcrSpan, SpecialistFinding, WorkflowRun
from app.db.session import SessionLocal
from app.llm.client import LlmNotConfiguredError, call_gemini_json
from app.mcp_client import call_mcp_tool
from app.ocr.extractor import normalize_numeric, redact_pii_text

logger = logging.getLogger(__name__)

MAX_COGNITIVE_ATTEMPTS = 2
LOW_CONFIDENCE_THRESHOLD = 0.92


class CitedField(BaseModel):
    field_name: str
    extracted_value: str
    ocr_span_id: str
    confidence: float = Field(default=0.95, ge=0.0, le=1.0)
    is_numeric: bool = True


class SpecialistExtractionOutput(BaseModel):
    domain: str
    findings: list[CitedField] = Field(default_factory=list)
    structured_details: dict[str, Any] = Field(default_factory=dict)


def _render_pdf_page_png(storage_uri: str, page_index: int = 0) -> bytes:
    path = Path(storage_uri)
    if not path.exists():
        raise FileNotFoundError(f"PDF not found for Vision OCR: {path}")
    with fitz.open(str(path)) as doc:
        page = doc[page_index]
        pix = page.get_pixmap(dpi=200)
        return pix.tobytes("png")


async def _run_vision_ocr_on_scanned_docs(
    loan_id: str,
    docs: list[LoanDocument],
) -> tuple[list[dict[str, Any]], int, int, Decimal]:
    """
    For any document with ocr_status='NEEDS_VISION_OCR' (e.g. FILE-C degraded paystub),
    render page 1 to PNG and invoke Gemini Flash Vision to extract anchored spans.
    """
    new_spans: list[dict[str, Any]] = []
    tot_in, tot_out, tot_cost = 0, 0, Decimal("0.000000")

    for doc in docs:
        if doc.ocr_status != "NEEDS_VISION_OCR":
            continue
        png_bytes = _render_pdf_page_png(doc.storage_uri, page_index=0)
        prompt = (
            "You are a mortgage document OCR reader. Read this scanned document image carefully. "
            "Extract every legible financial line item with its approximate normalized top-left bounding box "
            "[x0, y0, x1, y1] in [0.0, 1.0]. Return strict JSON: "
            '{"lines": [{"text": "...", "bbox": [x0, y0, x1, y1], "confidence": 0.78}]}. '
            "Never invent numbers not visible in the image."
        )
        res = await call_gemini_json(
            prompt=prompt,
            system_instruction="Strict OCR extraction from scanned US mortgage documents. Output JSON only.",
            model=settings.llm_frontier_model_snapshot,
            image_png_bytes=png_bytes,
        )
        tot_in += res.tokens_in
        tot_out += res.tokens_out
        tot_cost += res.cost_usd

        lines = res.data.get("lines") or []
        db = SessionLocal()
        try:
            orm_rows = []
            for ln in lines:
                raw = redact_pii_text(str(ln.get("text") or "").strip())
                if not raw:
                    continue
                bb = ln.get("bbox") or [0.05, 0.2, 0.95, 0.35]
                if len(bb) != 4:
                    bb = [0.05, 0.2, 0.95, 0.35]
                x0 = max(0.0, min(1.0, float(bb[0])))
                y0 = max(0.0, min(1.0, float(bb[1])))
                x1 = max(x0, min(1.0, float(bb[2])))
                y1 = max(y0, min(1.0, float(bb[3])))
                # Cap vision-scan confidence below 0.92 so forced human inspection triggers
                conf = min(0.84, max(0.30, float(ln.get("confidence", 0.78))))
                sid = uuid.uuid4()
                orm_rows.append(
                    OcrSpan(
                        span_id=sid,
                        doc_id=doc.doc_id,
                        page_num=1,
                        bbox_x0=x0,
                        bbox_y0=y0,
                        bbox_x1=x1,
                        bbox_y1=y1,
                        raw_text=raw,
                        normalized_numeric=normalize_numeric(raw),
                        confidence=conf,
                        is_injection_stripped=False,
                    )
                )
                new_spans.append(
                    {
                        "span_id": str(sid),
                        "doc_id": str(doc.doc_id),
                        "doc_type": doc.doc_type,
                        "filename": doc.filename,
                        "page_num": 1,
                        "bbox": [x0, y0, x1, y1],
                        "raw_text": raw,
                        "normalized_numeric": str(normalize_numeric(raw)) if normalize_numeric(raw) is not None else None,
                        "confidence": conf,
                        "from_vision_ocr": True,
                    }
                )
            if orm_rows:
                db.bulk_save_objects(orm_rows)
                db_doc = db.get(LoanDocument, doc.doc_id)
                if db_doc:
                    db_doc.ocr_status = "VISION_OCR_COMPLETED"
                db.commit()
        finally:
            db.close()

    return new_spans, tot_in, tot_out, tot_cost


def _load_read_only_spans_for_loan(loan_id: str) -> tuple[list[LoanDocument], list[dict[str, Any]]]:
    """Read-only context loader for specialists (GR-06: specialists never receive write sessions)."""
    db = SessionLocal()
    try:
        docs = (
            db.query(LoanDocument)
            .filter(LoanDocument.loan_id == loan_id)
            .order_by(LoanDocument.filename.asc())
            .all()
        )
        doc_map = {d.doc_id: d for d in docs}
        spans = (
            db.query(OcrSpan)
            .join(LoanDocument, OcrSpan.doc_id == LoanDocument.doc_id)
            .filter(LoanDocument.loan_id == loan_id, OcrSpan.is_injection_stripped.is_(False))
            .order_by(LoanDocument.filename.asc(), OcrSpan.page_num.asc(), OcrSpan.bbox_y0.asc())
            .all()
        )
        span_dicts = [
            {
                "span_id": str(s.span_id),
                "doc_id": str(s.doc_id),
                "doc_type": doc_map[s.doc_id].doc_type,
                "filename": doc_map[s.doc_id].filename,
                "page_num": s.page_num,
                "bbox": [s.bbox_x0, s.bbox_y0, s.bbox_x1, s.bbox_y1],
                "raw_text": s.raw_text,
                "normalized_numeric": str(s.normalized_numeric) if s.normalized_numeric is not None else None,
                "confidence": s.confidence,
                "from_vision_ocr": doc_map[s.doc_id].ocr_status == "VISION_OCR_COMPLETED",
            }
            for s in spans
        ]
        return docs, span_dicts
    finally:
        db.close()


def _build_specialist_prompt(domain: str, mismo: dict[str, Any], spans: list[dict[str, Any]], retry_feedback: str | None = None) -> tuple[str, str]:
    compact_spans = [
        {
            "span_id": s["span_id"],
            "doc_type": s["doc_type"],
            "filename": s["filename"],
            "page": s["page_num"],
            "text": s["raw_text"],
            "num": s["normalized_numeric"],
            "conf": s["confidence"],
        }
        for s in spans[:220]
    ]

    if domain == "income":
        domain_instructions = (
            "Extract income fields from Form 1003, Paystubs, and W-2s. "
            "Do NOT perform arithmetic or averaging (Zero-LLM-Math rule GR-01). "
            "Extract raw cited figures only: base_salary_monthly, ytd_gross, ytd_months_elapsed, "
            "prior_w2_gross, stated_monthly_income, bonus_ytd, prior_year_bonus. "
            "Every single finding MUST reference an exact `ocr_span_id` from the provided spans."
        )
    elif domain == "asset":
        domain_instructions = (
            "Extract asset and liability fields from Bank Statements, Credit Reports, and Borrower LOEs. "
            "Do NOT calculate 50% thresholds or DTI (Zero-LLM-Math rule GR-01). "
            "Extract findings for total_verified_liquid_assets, large deposits (> $1,000), and recurring monthly ACH debits. "
            "Also populate `structured_details` with:\n"
            '- `deposits`: [{"date": "YYYY-MM-DD", "amount": 7500.00, "description": "...", "is_sourced": false, "ocr_span_id": "..."}] '
            "(set is_sourced=true ONLY if a Borrower LOE / Bill of Sale document in the spans explicitly explains and documents that deposit)\n"
            '- `bank_recurring_debits`: [{"merchant": "...", "amount": 485.00, "frequency": "MONTHLY", "ocr_span_id": "..."}]\n'
            '- `credit_report_liabilities`: [{"creditor": "...", "monthly_payment": 320.00, "ocr_span_id": "..."}]\n'
            "Every finding MUST cite an exact `ocr_span_id` from the provided spans."
        )
    else:
        domain_instructions = (
            "Extract collateral & property fields from Purchase Contract, Appraisal, Title, and Form 1003: "
            "subject_property_address, purchase_price, appraised_value, title_vesting. "
            "Every finding MUST cite an exact `ocr_span_id` from the provided spans."
        )

    system_instruction = (
        f"You are the read-only {domain}_specialist in a regulated US mortgage pre-underwriting pipeline. "
        "NEVER compute math, NEVER invent numbers, NEVER invent span_ids. "
        "Output strict JSON matching: "
        '{"domain": "<domain>", "findings": [{"field_name": "...", "extracted_value": "...", "ocr_span_id": "<exact uuid from spans>", "confidence": 0.98, "is_numeric": true}], "structured_details": {}}.'
    )

    prompt = (
        f"DOMAIN: {domain}\n"
        f"INSTRUCTIONS: {domain_instructions}\n"
        f"MISMO_CONTEXT: {json.dumps(mismo)}\n"
        f"OCR_SPANS: {json.dumps(compact_spans)}\n"
    )
    if retry_feedback:
        prompt += f"\nATTEMPT-2 CORRECTION REQUIRED: {retry_feedback}\nYou MUST use exact verbatim numbers and exact span_ids from OCR_SPANS."

    return system_instruction, prompt


async def _run_single_specialist(
    loan_id: str,
    borrower_pair_id: str,
    domain: str,
    mismo: dict[str, Any],
    spans: list[dict[str, Any]],
    has_vision_scan: bool = False,
) -> dict[str, Any]:
    """
    Execute one read-only specialist with bounded cognitive retry (max_attempts=2)
    and Immutable OCR Anchor Guard verification via mcp-rules on Attempt 2 (GR-02).
    """
    span_by_id = {s["span_id"]: s for s in spans}
    total_in, total_out, total_cost = 0, 0, Decimal("0.000000")
    retry_feedback: str | None = None
    attempt_num = 0
    validated_findings: list[dict[str, Any]] = []
    structured_details: dict[str, Any] = {}
    anchor_guard_results: list[dict[str, Any]] = []

    for attempt in range(1, MAX_COGNITIVE_ATTEMPTS + 1):
        attempt_num = attempt
        sys_inst, prompt = _build_specialist_prompt(domain, mismo, spans, retry_feedback=retry_feedback)
        res = await call_gemini_json(
            prompt=prompt,
            system_instruction=sys_inst,
            model=settings.llm_fast_model_snapshot if attempt == 1 else settings.llm_frontier_model_snapshot,
        )
        total_in += res.tokens_in
        total_out += res.tokens_out
        total_cost += res.cost_usd

        try:
            parsed = SpecialistExtractionOutput.model_validate(res.data)
        except ValidationError as exc:
            retry_feedback = f"Schema validation failed: {exc}"
            if attempt < MAX_COGNITIVE_ATTEMPTS:
                continue
            break

        # Validate every finding references a real ocr_span_id (GR-04)
        invalid_refs = [f.field_name for f in parsed.findings if f.ocr_span_id not in span_by_id]
        if invalid_refs and attempt < MAX_COGNITIVE_ATTEMPTS:
            retry_feedback = f"Invalid or missing ocr_span_id for fields: {invalid_refs}"
            continue

        # On Vision-OCR degraded scans (e.g., FILE-C income), force Attempt-2 verification pass
        # so the Immutable OCR Anchor Guard and forced-inspection lock are rigorously exercised.
        if attempt == 1 and domain == "income" and has_vision_scan:
            retry_feedback = (
                "Source paystub came from a low-contrast degraded scan (Vision OCR). "
                "Re-verify every numeric income figure verbatim against the extracted OCR spans."
            )
            continue

        # Build verified findings; run mcp-rules verify_ocr_anchor_guard on Attempt 2 (GR-02)
        validated_findings = []
        structured_details = parsed.structured_details or {}
        for f in parsed.findings:
            span = span_by_id.get(f.ocr_span_id)
            if not span:
                continue

            requires_forced = attempt == 2 or float(f.confidence) < LOW_CONFIDENCE_THRESHOLD or float(span["confidence"]) < LOW_CONFIDENCE_THRESHOLD
            anchor_status = "NOT_REQUIRED_ATTEMPT_1"

            if attempt == 2 and f.is_numeric:
                try:
                    guard = await call_mcp_tool(
                        loan_id=loan_id,
                        tool_name="verify_ocr_anchor_guard",
                        payload={
                            "proposed_numeric_value": f.extracted_value,
                            "ocr_span_id": f.ocr_span_id,
                            "ocr_raw_text": span["raw_text"],
                        },
                    )
                    anchor_guard_results.append(guard)
                    anchor_status = guard.get("action", "SHORT_CIRCUIT_HUMAN")
                    if not guard.get("anchored", False):
                        requires_forced = True
                except Exception as exc:
                    logger.warning("OCR Anchor Guard call failed for %s: %s", loan_id, exc)
                    anchor_status = "SHORT_CIRCUIT_HUMAN"
                    requires_forced = True

            validated_findings.append(
                {
                    "borrower_pair_id": borrower_pair_id,
                    "domain": domain,
                    "field_name": f.field_name,
                    "extracted_value": f.extracted_value,
                    "ocr_span_id": f.ocr_span_id,
                    "doc_id": span["doc_id"],
                    "filename": span["filename"],
                    "page_num": span["page_num"],
                    "bbox": span["bbox"],
                    "confidence": min(float(f.confidence), float(span["confidence"])),
                    "attempt_num": attempt,
                    "requires_forced_inspection": requires_forced,
                    "anchor_guard_action": anchor_status,
                }
            )
        break

    return {
        "domain": domain,
        "attempt_num": attempt_num,
        "max_attempts": MAX_COGNITIVE_ATTEMPTS,
        "findings": validated_findings,
        "structured_details": structured_details,
        "anchor_guard_results": anchor_guard_results,
        "tokens_in": total_in,
        "tokens_out": total_out,
        "cost_usd": str(total_cost),
    }


async def run_parallel_specialists(
    loan_id: str,
    borrower_pair_id: str,
    mismo_payload: dict[str, Any],
    dirty_domains: list[str],
    run_id: str | None = None,
) -> dict[str, Any]:
    """
    Fan out concurrently across Income, Asset, and Collateral read-only specialists,
    persist findings to `specialist_findings`, and log token/cost telemetry to `workflow_runs`.
    """
    docs, spans = _load_read_only_spans_for_loan(loan_id)
    has_vision_scan = any(d.ocr_status in ("NEEDS_VISION_OCR", "VISION_OCR_COMPLETED") for d in docs)

    vision_in, vision_out, vision_cost = 0, 0, Decimal("0.000000")
    if any(d.ocr_status == "NEEDS_VISION_OCR" for d in docs):
        new_vision_spans, vision_in, vision_out, vision_cost = await _run_vision_ocr_on_scanned_docs(loan_id, docs)
        spans.extend(new_vision_spans)

    # Filter spans per domain to keep prompts tight while preserving cross-doc visibility
    domain_doc_filters = {
        "income": {"FORM_1003", "W2", "PAYSTUB"},
        "asset": {"FORM_1003", "BANK_STATEMENT", "BORROWER_LOE", "OTHER"},
        "collateral": {"FORM_1003", "PURCHASE_CONTRACT", "OTHER"},
    }

    tasks = []
    for domain in dirty_domains:
        allowed_types = domain_doc_filters.get(domain, set())
        dom_spans = [s for s in spans if s["doc_type"] in allowed_types] or spans
        tasks.append(
            _run_single_specialist(
                loan_id=loan_id,
                borrower_pair_id=borrower_pair_id,
                domain=domain,
                mismo=mismo_payload,
                spans=dom_spans,
                has_vision_scan=has_vision_scan,
            )
        )

    results = await asyncio.gather(*tasks)

    total_in = vision_in + sum(r["tokens_in"] for r in results)
    total_out = vision_out + sum(r["tokens_out"] for r in results)
    total_cost = vision_cost + sum(Decimal(r["cost_usd"]) for r in results)

    # Persist specialist findings idempotently per (loan_id, domain) & update workflow_runs telemetry
    db = SessionLocal()
    try:
        for res in results:
            domain = res["domain"]
            db.query(SpecialistFinding).filter(
                SpecialistFinding.loan_id == loan_id,
                SpecialistFinding.domain == domain,
            ).delete(synchronize_session=False)

            for f in res["findings"]:
                db.add(
                    SpecialistFinding(
                        finding_id=uuid.uuid4(),
                        loan_id=loan_id,
                        borrower_pair_id=f["borrower_pair_id"],
                        domain=domain,
                        field_name=f["field_name"],
                        extracted_value=str(f["extracted_value"]),
                        ocr_span_id=uuid.UUID(f["ocr_span_id"]),
                        page_num=f["page_num"],
                        bbox={
                            "x0": f["bbox"][0],
                            "y0": f["bbox"][1],
                            "x1": f["bbox"][2],
                            "y1": f["bbox"][3],
                        },
                        confidence=f["confidence"],
                        attempt_num=f["attempt_num"],
                        requires_forced_inspection=f["requires_forced_inspection"],
                    )
                )

        if run_id:
            run = db.get(WorkflowRun, uuid.UUID(run_id))
            if run:
                run.tokens_in = (run.tokens_in or 0) + total_in
                run.tokens_out = (run.tokens_out or 0) + total_out
                run.cost_usd = (run.cost_usd or Decimal("0.000000")) + total_cost

        db.commit()
    finally:
        db.close()

    by_domain = {r["domain"]: r for r in results}
    return {
        "borrower_pair_id": borrower_pair_id,
        "domains": by_domain,
        "tokens_in": total_in,
        "tokens_out": total_out,
        "cost_usd": str(total_cost),
    }
