import asyncio
from decimal import Decimal
import uuid

from app.db.models import Loan, LoanDocument, OcrSpan, SpecialistFinding, WorkflowRun
from app.db.session import SessionLocal
from app.graph import agents as agents_mod
from app.llm.client import LlmResult


def _seed_loan_with_spans(loan_id: str, scanned: bool = False) -> dict[str, str]:
    db = SessionLocal()
    try:
        existing = db.get(Loan, loan_id)
        if existing:
            db.delete(existing)
            db.commit()

        loan = Loan(
            loan_id=loan_id,
            borrower_pair_id="BP-01",
            mismo_payload={"loan_id": loan_id, "stated_base_monthly_income": 10850.0 if scanned else 12500.0},
            los_state_hash=f"hash-{loan_id}",
            status="INGESTED",
        )
        db.add(loan)
        db.flush()

        paystub_id = uuid.uuid4()
        bank_id = uuid.uuid4()
        title_id = uuid.uuid4()
        db.add_all(
            [
                LoanDocument(
                    doc_id=paystub_id,
                    loan_id=loan_id,
                    borrower_pair_id="BP-01",
                    doc_type="PAYSTUB",
                    filename="02_Paystub.pdf",
                    sha256="sha-paystub",
                    page_count=1,
                    storage_uri="/tmp/fake_paystub.pdf",
                    ocr_status="VISION_OCR_COMPLETED" if scanned else "COMPLETED",
                ),
                LoanDocument(
                    doc_id=bank_id,
                    loan_id=loan_id,
                    borrower_pair_id="BP-01",
                    doc_type="BANK_STATEMENT",
                    filename="03_Bank.pdf",
                    sha256="sha-bank",
                    page_count=1,
                    storage_uri="/tmp/fake_bank.pdf",
                    ocr_status="COMPLETED",
                ),
                LoanDocument(
                    doc_id=title_id,
                    loan_id=loan_id,
                    borrower_pair_id="BP-01",
                    doc_type="PURCHASE_CONTRACT",
                    filename="04_Purchase.pdf",
                    sha256="sha-title",
                    page_count=1,
                    storage_uri="/tmp/fake_title.pdf",
                    ocr_status="COMPLETED",
                ),
            ]
        )
        db.flush()

        inc_span = uuid.uuid4()
        ast_span = uuid.uuid4()
        col_span = uuid.uuid4()
        db.add_all(
            [
                OcrSpan(
                    span_id=inc_span,
                    doc_id=paystub_id,
                    page_num=1,
                    bbox_x0=0.1,
                    bbox_y0=0.2,
                    bbox_x1=0.6,
                    bbox_y1=0.24,
                    raw_text="Gross Pay (Monthly): $10,850.00" if scanned else "Gross Pay (Monthly): $12,500.00",
                    normalized_numeric=Decimal("10850.0000") if scanned else Decimal("12500.0000"),
                    confidence=0.78 if scanned else 0.99,
                    is_injection_stripped=False,
                ),
                OcrSpan(
                    span_id=ast_span,
                    doc_id=bank_id,
                    page_num=1,
                    bbox_x0=0.1,
                    bbox_y0=0.3,
                    bbox_x1=0.6,
                    bbox_y1=0.34,
                    raw_text="Ending Balance: $145,000.00",
                    normalized_numeric=Decimal("145000.0000"),
                    confidence=0.99,
                    is_injection_stripped=False,
                ),
                OcrSpan(
                    span_id=col_span,
                    doc_id=title_id,
                    page_num=1,
                    bbox_x0=0.1,
                    bbox_y0=0.4,
                    bbox_x1=0.6,
                    bbox_y1=0.44,
                    raw_text="Purchase Price: $525,000.00",
                    normalized_numeric=Decimal("525000.0000"),
                    confidence=0.99,
                    is_injection_stripped=False,
                ),
            ]
        )

        run_id = uuid.uuid4()
        db.add(
            WorkflowRun(
                run_id=run_id,
                loan_id=loan_id,
                thread_id=loan_id,
                model_snapshot_id="gemini-2.5-flash",
                rule_pkg_ver="fnma-2026.1",
                status="RUNNING",
            )
        )
        db.commit()
        return {
            "inc_span": str(inc_span),
            "ast_span": str(ast_span),
            "col_span": str(col_span),
            "run_id": str(run_id),
        }
    finally:
        db.close()


def test_parallel_specialists_and_attempt2_anchor_guard(monkeypatch):
    loan_id = "TEST-SPEC-FILE-C"
    ids = _seed_loan_with_spans(loan_id, scanned=True)

    async def _fake_gemini(prompt: str, system_instruction: str, model: str | None = None, **kwargs):
        if "DOMAIN: income" in prompt:
            data = {
                "domain": "income",
                "findings": [
                    {
                        "field_name": "base_salary_monthly",
                        "extracted_value": "10850.00",
                        "ocr_span_id": ids["inc_span"],
                        "confidence": 0.78,
                        "is_numeric": True,
                    }
                ],
                "structured_details": {},
            }
        elif "DOMAIN: asset" in prompt:
            data = {
                "domain": "asset",
                "findings": [
                    {
                        "field_name": "total_verified_liquid_assets",
                        "extracted_value": "145000.00",
                        "ocr_span_id": ids["ast_span"],
                        "confidence": 0.99,
                        "is_numeric": True,
                    }
                ],
                "structured_details": {"deposits": [], "bank_recurring_debits": [], "credit_report_liabilities": []},
            }
        else:
            data = {
                "domain": "collateral",
                "findings": [
                    {
                        "field_name": "purchase_price",
                        "extracted_value": "525000.00",
                        "ocr_span_id": ids["col_span"],
                        "confidence": 0.99,
                        "is_numeric": True,
                    }
                ],
                "structured_details": {},
            }
        return LlmResult(
            data=data,
            tokens_in=400,
            tokens_out=120,
            cost_usd=Decimal("0.000132"),
            model_snapshot_id="gemini-2.5-flash",
            latency_ms=150,
        )

    monkeypatch.setattr(agents_mod, "call_gemini_json", _fake_gemini)

    res = asyncio.run(
        agents_mod.run_parallel_specialists(
            loan_id=loan_id,
            borrower_pair_id="BP-01",
            mismo_payload={"loan_id": loan_id},
            dirty_domains=["income", "asset", "collateral"],
            run_id=ids["run_id"],
        )
    )

    # All 3 domains executed
    assert set(res["domains"].keys()) == {"income", "asset", "collateral"}

    # FILE-C degraded scan forced Attempt 2 + live mcp-rules Anchor Guard + forced inspection
    inc = res["domains"]["income"]
    assert inc["attempt_num"] == 2
    assert len(inc["anchor_guard_results"]) == 1
    assert inc["anchor_guard_results"][0]["action"] == "ACCEPT"
    assert inc["findings"][0]["requires_forced_inspection"] is True

    # Verify Postgres specialist_findings & workflow_runs token/cost accounting
    db = SessionLocal()
    try:
        saved = db.query(SpecialistFinding).filter(SpecialistFinding.loan_id == loan_id).all()
        assert len(saved) == 3
        inc_row = next(r for r in saved if r.domain == "income")
        assert inc_row.attempt_num == 2
        assert inc_row.requires_forced_inspection is True
        assert str(inc_row.ocr_span_id) == ids["inc_span"]

        run = db.get(WorkflowRun, uuid.UUID(ids["run_id"]))
        assert run.tokens_in > 0
        assert run.tokens_out > 0
        assert run.cost_usd > Decimal("0")
    finally:
        db.close()
