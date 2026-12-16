import hashlib
from pathlib import Path
import uuid

import fitz

from app.db.models import Loan, LoanDocument, StagedCondition
from app.db.session import SessionLocal
import app.graph.workflow as wf


def _make_pdf(path: Path, lines: list[str]) -> str:
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)
    y = 72
    for line in lines:
        page.insert_text((54, y), line, fontsize=11)
        y += 18
    doc.save(str(path))
    doc.close()
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_file_b_hitl_interrupt_and_asset_only_delta_resume(tmp_path: Path, monkeypatch):
    """
    US-13 / FR-06 / RSK-02 verification:
    1. Initial FILE-B run pauses durably at strictly pure `hitl_interrupt` (`next_nodes == ['hitl_interrupt']`).
    2. Uploading `06_Borrower_LOE_Large_Deposit_and_Bill_of_Sale.pdf` (`BORROWER_LOE`) and resuming
       triggers `pre_resume_drift_guard` with `dirty_domains == ['asset']`.
    3. Re-runs ONLY `asset` specialist (0 replayed `income` or `collateral` LLM calls).
    4. Clears ONLY `LOE_LARGE_DEPOSIT` (preserving audit history + `cleared_by_doc_id`) while
       keeping `UNDISCLOSED_ACH_EXPLANATION` as `PENDING_REVIEW`.
    5. Clean `COMMIT` resume with no drift finishes via `outbox_commit` -> END with 0 specialist replays.
    """
    loan_id = f"TEST-HITL-{uuid.uuid4().hex[:8]}"

    p_1003 = tmp_path / "01_1003.pdf"
    p_bank = tmp_path / "04_Bank_Statement.pdf"
    p_loe = tmp_path / "06_Borrower_LOE_Large_Deposit_and_Bill_of_Sale.pdf"

    sha_1003 = _make_pdf(p_1003, ["Uniform Residential Loan Application", "Borrower: Marcus Vance", "Base Monthly Income: $14,000.00"])
    sha_bank = _make_pdf(p_bank, ["Checking Statement", "Ending Balance: $152,000.00", "10/18/2026 Mobile Check Deposit $7,500.00", "ACH APEX AUTO FINANCE $485.00"])
    sha_loe = _make_pdf(p_loe, ["Letter of Explanation", "Proceeds from sale of personal vehicle ($7,500.00) on 10/18/2026. Bill of Sale attached."])

    mismo = {
        "borrower_full_name": "Marcus Vance",
        "stated_base_monthly_income": 14000.00,
        "stated_liquid_assets_total": 152000.00,
        "required_cash_to_close": 148000.00,
        "required_reserve_months": 2,
        "stated_monthly_housing_piti": 3650.00,
        "stated_monthly_non_housing_debts": 620.00,
    }

    db = SessionLocal()
    try:
        db.add(
            Loan(
                loan_id=loan_id,
                borrower_pair_id="BP-01",
                mismo_payload=mismo,
                los_state_hash="los-hash-v1",
                doc_bundle_sha256="bundle-v1",
                status="INGESTED",
            )
        )
        db.flush()
        db.add(
            LoanDocument(
                doc_id=uuid.uuid4(),
                loan_id=loan_id,
                borrower_pair_id="BP-01",
                doc_type="FORM_1003",
                filename=p_1003.name,
                sha256=sha_1003,
                page_count=1,
                storage_uri=str(p_1003),
                ocr_status="PENDING",
            )
        )
        db.add(
            LoanDocument(
                doc_id=uuid.uuid4(),
                loan_id=loan_id,
                borrower_pair_id="BP-01",
                doc_type="BANK_STATEMENT",
                filename=p_bank.name,
                sha256=sha_bank,
                page_count=1,
                storage_uri=str(p_bank),
                ocr_status="PENDING",
            )
        )
        db.commit()
    finally:
        db.close()

    # Spy on domain invocations to prove 0 replayed income/collateral calls on LOE delta-resume
    domain_call_counts = {"income": 0, "asset": 0, "collateral": 0}
    router_call_count = {"count": 0}

    async def fake_gemini_router(**kwargs):
        router_call_count["count"] += 1

        class _Res:
            data = {"complexity_tier": 2, "reasons": ["Large deposit and undisclosed ACH"]}
            model_snapshot_id = "gemini-3.5-flash-lite"
            tokens_in = 100
            tokens_out = 20
            cost_usd = 0
            latency_ms = 5

        return _Res()

    async def fake_run_parallel_specialists(loan_id, borrower_pair_id, mismo_payload, dirty_domains, run_id=None):
        db_inner = SessionLocal()
        try:
            has_loe = (
                db_inner.query(LoanDocument)
                .filter(LoanDocument.loan_id == loan_id, LoanDocument.doc_type == "BORROWER_LOE")
                .count()
                > 0
            )
        finally:
            db_inner.close()

        domains_out = {}
        for dom in dirty_domains:
            domain_call_counts[dom] += 1
            if dom == "income":
                domains_out["income"] = {
                    "domain": "income",
                    "attempt_num": 1,
                    "max_attempts": 2,
                    "findings": [
                        {"field_name": "base_salary_monthly", "extracted_value": "12000.00"},
                        {"field_name": "ytd_gross", "extracted_value": "132000.00"},
                        {"field_name": "ytd_months_elapsed", "extracted_value": "11"},
                        {"field_name": "prior_w2_gross", "extracted_value": "144000.00"},
                    ],
                    "structured_details": {},
                    "anchor_guard_results": [],
                    "tokens_in": 100,
                    "tokens_out": 20,
                    "cost_usd": "0.000100",
                }
            elif dom == "asset":
                domains_out["asset"] = {
                    "domain": "asset",
                    "attempt_num": 1,
                    "max_attempts": 2,
                    "findings": [{"field_name": "total_verified_liquid_assets", "extracted_value": "152000.00"}],
                    "structured_details": {
                        "deposits": [
                            {
                                "date": "2026-10-18",
                                "amount": 7500.00,
                                "description": "Mobile Check Deposit",
                                "is_sourced": has_loe,
                            }
                        ],
                        "bank_recurring_debits": [
                            {"merchant": "APEX AUTO FINANCE", "amount": 485.00, "frequency": "MONTHLY"}
                        ],
                        "credit_report_liabilities": [
                            {"creditor": "CHASE CARD SERVICES", "monthly_payment": 320.00}
                        ],
                    },
                    "anchor_guard_results": [],
                    "tokens_in": 100,
                    "tokens_out": 20,
                    "cost_usd": "0.000100",
                }
            elif dom == "collateral":
                domains_out["collateral"] = {
                    "domain": "collateral",
                    "attempt_num": 1,
                    "max_attempts": 2,
                    "findings": [{"field_name": "purchase_price", "extracted_value": "675000.00"}],
                    "structured_details": {},
                    "anchor_guard_results": [],
                    "tokens_in": 100,
                    "tokens_out": 20,
                    "cost_usd": "0.000100",
                }

        return {
            "borrower_pair_id": borrower_pair_id,
            "domains": domains_out,
            "tokens_in": 100 * len(dirty_domains),
            "tokens_out": 20 * len(dirty_domains),
            "cost_usd": "0.000100",
        }

    monkeypatch.setattr(wf, "is_llm_configured", lambda: True)
    monkeypatch.setattr(wf, "call_gemini_json", fake_gemini_router)
    monkeypatch.setattr(wf, "run_parallel_specialists", fake_run_parallel_specialists)

    # Phase 1: Initial run pauses durably at hitl_interrupt
    res1 = wf.run_workflow_for_loan(loan_id)
    assert res1["status"] == "DOSSIER_READY"
    assert res1["next_nodes"] == ["hitl_interrupt"]
    assert wf.is_paused_at_hitl(loan_id) is True
    assert domain_call_counts == {"income": 1, "asset": 1, "collateral": 1}
    assert router_call_count["count"] == 1

    staged_before = {c["condition_code"]: c["status"] for c in res1["staged_conditions"]}
    assert staged_before == {
        "LOE_LARGE_DEPOSIT": "PENDING_REVIEW",
        "UNDISCLOSED_ACH_EXPLANATION": "PENDING_REVIEW",
    }

    # Phase 2: Mid-demo upload of FILE-B Borrower LOE PDF
    loe_doc_id = uuid.uuid4()
    db = SessionLocal()
    try:
        db.add(
            LoanDocument(
                doc_id=loe_doc_id,
                loan_id=loan_id,
                borrower_pair_id="BP-01",
                doc_type="BORROWER_LOE",
                filename=p_loe.name,
                sha256=sha_loe,
                page_count=1,
                storage_uri=str(p_loe),
                ocr_status="PENDING",
            )
        )
        loan = db.get(Loan, loan_id)
        loan.doc_bundle_sha256 = "bundle-v2-with-loe"
        db.commit()
    finally:
        db.close()

    # Resume via run_workflow_for_loan (same path webhook uses!)
    res2 = wf.run_workflow_for_loan(loan_id)
    assert res2["status"] == "DOSSIER_READY"
    assert res2["next_nodes"] == ["hitl_interrupt"]

    # CRITICAL RSK-02 / FR-06 ASSERTIONS:
    # 0 replayed income, collateral, or router LLM calls — ONLY asset ran again!
    assert domain_call_counts == {"income": 1, "asset": 2, "collateral": 1}
    assert router_call_count["count"] == 1

    # LOE_LARGE_DEPOSIT is CLEARED (audit history retained), UNDISCLOSED_ACH_EXPLANATION stays PENDING_REVIEW
    staged_after = {c["condition_code"]: c["status"] for c in res2["staged_conditions"]}
    assert staged_after == {
        "LOE_LARGE_DEPOSIT": "CLEARED",
        "UNDISCLOSED_ACH_EXPLANATION": "PENDING_REVIEW",
    }

    db = SessionLocal()
    try:
        loe_row = (
            db.query(StagedCondition)
            .filter(StagedCondition.loan_id == loan_id, StagedCondition.condition_code == "LOE_LARGE_DEPOSIT")
            .first()
        )
        assert loe_row is not None
        assert loe_row.status == "CLEARED"
        assert loe_row.cleared_by_doc_id == loe_doc_id
    finally:
        db.close()

    # Phase 3: Human approves COMMIT with no further drift -> outbox_commit -> END (0 LLM calls)
    res3 = wf.resume_workflow_for_loan(
        loan_id=loan_id,
        action="COMMIT",
        resume_reason="human_underwriter_commit",
        approved_by="uw_sarah_01",
    )
    assert res3["status"] == "COMMITTED"
    assert res3["next_nodes"] == []
    assert domain_call_counts == {"income": 1, "asset": 2, "collateral": 1}
    assert router_call_count["count"] == 1
