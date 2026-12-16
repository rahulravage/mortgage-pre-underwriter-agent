from pathlib import Path
import uuid

import fitz

from app.db.models import Loan, LoanDocument
from app.db.session import SessionLocal
from app.graph.workflow import get_workflow_checkpoint, run_workflow_for_loan


def _seed_loan(loan_id: str, mismo: dict, docs: list[dict]) -> None:
    db = SessionLocal()
    try:
        existing = db.get(Loan, loan_id)
        if existing:
            db.delete(existing)
            db.commit()

        loan = Loan(
            loan_id=loan_id,
            borrower_pair_id="BP-01",
            mismo_payload=mismo,
            los_state_hash=f"hash-{loan_id}",
            status="INGESTED",
        )
        db.add(loan)
        db.flush()
        for d in docs:
            db.add(
                LoanDocument(
                    doc_id=uuid.uuid4(),
                    loan_id=loan_id,
                    borrower_pair_id="BP-01",
                    doc_type=d["doc_type"],
                    filename=d["filename"],
                    sha256=d.get("sha256", "test-sha"),
                    page_count=1,
                    storage_uri=d.get("storage_uri", "/tmp/nonexistent.pdf"),
                    ocr_status=d.get("ocr_status", "COMPLETED"),
                )
            )
        db.commit()
    finally:
        db.close()


def test_tier3_k1_escalates_immediately_with_zero_math_and_persists_checkpoint():
    loan_id = "TEST-TIER3-K1"
    _seed_loan(
        loan_id,
        mismo={"borrower_full_name": "Devon Sterling", "self_employed_pct": 60.0},
        docs=[
            {"doc_type": "FORM_1003", "filename": "01_Uniform_Residential_Loan_Application_1003.pdf"},
            {"doc_type": "K1_1120S", "filename": "02_Schedule_K1_Form_1120S.pdf"},
            {"doc_type": "K1_1065", "filename": "03_Schedule_K1_Form_1065.pdf"},
        ],
    )

    res = run_workflow_for_loan(loan_id)
    assert res["complexity_tier"] == 3
    assert res["status"] == "ESCALATED_HUMAN_UW"
    assert res["escalation"]["event_type"] == "workflow.escalate_human_uw"
    assert res["escalation"]["math_executed"] is False
    assert res["escalation"]["staged_conditions_count"] == 0

    ckpt = get_workflow_checkpoint(loan_id)
    assert ckpt is not None
    assert ckpt["complexity_tier"] == 3
    assert ckpt["status"] == "ESCALATED_HUMAN_UW"


def test_tier1_clean_w2_routes_to_specialist_fanout():
    loan_id = "TEST-TIER1-W2"
    _seed_loan(
        loan_id,
        mismo={
            "borrower_full_name": "Sarah Jenkins",
            "stated_base_monthly_income": 12500.0,
            "stated_liquid_assets_total": 145000.0,
            "required_cash_to_close": 115000.0,
            "stated_monthly_housing_piti": 2850.0,
            "stated_monthly_non_housing_debts": 450.0,
        },
        docs=[
            {"doc_type": "FORM_1003", "filename": "01_1003.pdf"},
            {"doc_type": "W2", "filename": "02_W2.pdf"},
            {"doc_type": "PAYSTUB", "filename": "03_Paystub.pdf"},
        ],
    )

    res = run_workflow_for_loan(loan_id)
    assert res["complexity_tier"] == 1
    assert res["status"] in ("DOSSIER_READY", "SPECIALISTS_COMPLETED", "AWAITING_LLM_API_KEY")
    assert res["escalation"] is None


def test_tier2_degraded_scan_routes_to_tier2(tmp_path: Path):
    scan_pdf = tmp_path / "02_Paystub_Scanned.pdf"
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 120), "Gross Pay (Monthly): $10,850.00", fontsize=14)
    doc.save(str(scan_pdf))
    doc.close()

    loan_id = "TEST-TIER2-SCAN"
    _seed_loan(
        loan_id,
        mismo={
            "borrower_full_name": "Elena Rostova",
            "stated_base_monthly_income": 10850.0,
            "stated_liquid_assets_total": 122000.0,
            "required_cash_to_close": 104000.0,
            "stated_monthly_housing_piti": 2580.0,
            "stated_monthly_non_housing_debts": 390.0,
        },
        docs=[
            {"doc_type": "FORM_1003", "filename": "01_1003.pdf", "ocr_status": "COMPLETED"},
            {
                "doc_type": "PAYSTUB",
                "filename": "02_Paystub_Scanned.pdf",
                "ocr_status": "NEEDS_VISION_OCR",
                "storage_uri": str(scan_pdf),
            },
        ],
    )

    res = run_workflow_for_loan(loan_id)
    assert res["complexity_tier"] == 2
    assert res["status"] in ("DOSSIER_READY", "SPECIALISTS_COMPLETED", "AWAITING_LLM_API_KEY")
    assert res["escalation"] is None
