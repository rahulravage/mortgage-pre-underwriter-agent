from pathlib import Path
import uuid

from fastapi.testclient import TestClient
import fitz

from app.db.models import (
    HumanOverride,
    Loan,
    LoanDocument,
    OcrSpan,
    SpecialistFinding,
    TransactionalOutbox,
    WorkflowRun,
)
from app.db.session import SessionLocal
from app.main import app

client = TestClient(app)


def _seed_file_c_locked_loan(tmp_path: Path) -> tuple[str, str, str]:
    loan_id = f"TEST-API-LOCK-{uuid.uuid4().hex[:8]}"
    pdf_path = tmp_path / "02_Paystub_Scanned.pdf"
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 120), "Gross Pay (Monthly): $10,850.00", fontsize=12)
    doc.save(str(pdf_path))
    doc.close()

    doc_id = uuid.uuid4()
    span_id = uuid.uuid4()
    finding_id = uuid.uuid4()

    db = SessionLocal()
    try:
        db.add(
            Loan(
                loan_id=loan_id,
                borrower_pair_id="BP-01",
                mismo_payload={
                    "borrower_full_name": "Elena Rostova",
                    "loan_amount": 380000,
                    "stated_base_monthly_income": 10850.00,
                    "stated_liquid_assets_total": 122000.00,
                    "required_cash_to_close": 104000.00,
                    "required_reserve_months": 2,
                    "stated_monthly_housing_piti": 2580.00,
                    "stated_monthly_non_housing_debts": 390.00,
                },
                los_state_hash=f"hash-{loan_id}",
                doc_bundle_sha256="sha-file-c-v1",
                complexity_tier=2,
                status="DOSSIER_READY",
            )
        )
        db.flush()
        db.add(
            LoanDocument(
                doc_id=doc_id,
                loan_id=loan_id,
                borrower_pair_id="BP-01",
                doc_type="PAYSTUB",
                filename=pdf_path.name,
                sha256="sha-paystub-c",
                page_count=1,
                storage_uri=str(pdf_path),
                ocr_status="VISION_OCR_COMPLETED",
            )
        )
        db.flush()
        db.add(
            OcrSpan(
                span_id=span_id,
                doc_id=doc_id,
                page_num=1,
                bbox_x0=0.10,
                bbox_y0=0.14,
                bbox_x1=0.65,
                bbox_y1=0.18,
                raw_text="Gross Pay (Monthly): $10,850.00",
                confidence=0.78,
                is_injection_stripped=False,
            )
        )
        db.add(
            WorkflowRun(
                run_id=uuid.uuid4(),
                loan_id=loan_id,
                thread_id=loan_id,
                model_snapshot_id="gemini-3.5-flash-lite",
                rule_pkg_ver="fnma-2026.1",
                status="DOSSIER_READY",
                tokens_in=1500,
                tokens_out=250,
            )
        )
        db.flush()
        db.add(
            SpecialistFinding(
                finding_id=finding_id,
                loan_id=loan_id,
                borrower_pair_id="BP-01",
                domain="income",
                field_name="base_salary_monthly",
                extracted_value="10850.00",
                ocr_span_id=span_id,
                page_num=1,
                bbox={"x0": 0.10, "y0": 0.14, "x1": 0.65, "y1": 0.18},
                confidence=0.78,
                attempt_num=2,
                requires_forced_inspection=True,
                inspected_at=None,
            )
        )
        db.commit()
    finally:
        db.close()

    return loan_id, str(doc_id), str(finding_id)


def test_commit_lock_enforced_422_then_unlocked_after_inspect_and_idempotent_commit(tmp_path: Path):
    loan_id, doc_id, finding_id = _seed_file_c_locked_loan(tmp_path)

    # 1. GET /api/loans shows loan with commit_locked=True
    r_list = client.get("/api/loans")
    assert r_list.status_code == 200
    found = next(x for x in r_list.json()["loans"] if x["loan_id"] == loan_id)
    assert found["commit_locked"] is True
    assert found["uninspected_count"] == 1

    # 2. GET /api/loans/{loan_id}/dossier returns findings with bbox + commit_lock
    r_dos = client.get(f"/api/loans/{loan_id}/dossier")
    assert r_dos.status_code == 200
    dos = r_dos.json()
    assert dos["commit_lock"]["locked"] is True
    assert len(dos["specialist_findings"]) == 1
    assert dos["specialist_findings"][0]["doc_id"] == doc_id

    # 3. GET /api/loans/{loan_id}/documents/{doc_id}/pdf streams valid PDF
    r_pdf = client.get(f"/api/loans/{loan_id}/documents/{doc_id}/pdf")
    assert r_pdf.status_code == 200
    assert r_pdf.headers["content-type"] == "application/pdf"
    assert r_pdf.content.startswith(b"%PDF")

    # 4. POST /commit MUST return HTTP 422 before visual inspection
    r_blocked = client.post(f"/api/loans/{loan_id}/commit", json={"actor_id": "uw_elena_reviewer"})
    assert r_blocked.status_code == 422
    assert r_blocked.json()["detail"]["error"] == "FORCED_INSPECTION_REQUIRED"

    # 5. POST /findings/{finding_id}/inspect unlocks commit_lock
    r_insp = client.post(
        f"/api/loans/{loan_id}/findings/{finding_id}/inspect",
        json={"actor_id": "uw_elena_reviewer"},
    )
    assert r_insp.status_code == 200
    assert r_insp.json()["commit_lock"]["locked"] is False
    assert r_insp.json()["commit_lock"]["uninspected_count"] == 0

    # 6. POST /override enforces 4-code taxonomy and recalculates deterministic rules
    r_bad_ov = client.post(
        f"/api/loans/{loan_id}/override",
        json={
            "finding_id": finding_id,
            "new_value": "10900.00",
            "reason_code": "INVALID_CODE",
            "actor_id": "uw_elena_reviewer",
        },
    )
    assert r_bad_ov.status_code == 422

    r_ov = client.post(
        f"/api/loans/{loan_id}/override",
        json={
            "finding_id": finding_id,
            "new_value": "10850.00",
            "reason_code": "OCR_MISREAD",
            "actor_id": "uw_elena_reviewer",
            "notes": "Verified exact gross pay on scanned paystub",
        },
    )
    assert r_ov.status_code == 200
    assert r_ov.json()["rules_recalculated"] is True

    db = SessionLocal()
    try:
        assert db.query(HumanOverride).filter(HumanOverride.loan_id == loan_id).count() == 1
    finally:
        db.close()

    # 7. POST /commit succeeds HTTP 200 and writes exactly 1 idempotent outbox row
    r_commit1 = client.post(f"/api/loans/{loan_id}/commit", json={"actor_id": "uw_elena_reviewer"})
    assert r_commit1.status_code == 200
    assert r_commit1.json()["committed"] is True
    assert r_commit1.json()["duplicate_commit"] is False

    # Repeat commit is idempotent (0 duplicate outbox rows)
    r_commit2 = client.post(f"/api/loans/{loan_id}/commit", json={"actor_id": "uw_elena_reviewer"})
    assert r_commit2.status_code == 200
    assert r_commit2.json()["duplicate_commit"] is True

    db = SessionLocal()
    try:
        assert db.query(TransactionalOutbox).filter(TransactionalOutbox.loan_id == loan_id).count() == 1
    finally:
        db.close()


def test_sse_stream_emits_initial_snapshot(tmp_path: Path):
    loan_id, _, _ = _seed_file_c_locked_loan(tmp_path)
    r = client.get(f"/api/loans/{loan_id}/stream?once=true")
    assert r.status_code == 200
    assert "text/event-stream" in r.headers["content-type"]
    assert "event: snapshot" in r.text
    assert loan_id in r.text
