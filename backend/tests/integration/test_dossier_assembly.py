import asyncio
from pathlib import Path
import uuid

from app.db.models import Loan, RuleAuditLog, StagedCondition, WorkflowRun
from app.db.session import SessionLocal
from app.graph.rule_gate import assemble_dossier_and_stage_conditions, execute_deterministic_rule_gate


def _seed_loan_and_run(loan_id: str, mismo: dict, tier: int) -> str:
    db = SessionLocal()
    try:
        existing = db.get(Loan, loan_id)
        if existing:
            db.delete(existing)
            db.commit()

        db.add(
            Loan(
                loan_id=loan_id,
                borrower_pair_id="BP-01",
                mismo_payload=mismo,
                los_state_hash=f"hash-{loan_id}",
                complexity_tier=tier,
                status="SPECIALISTS_COMPLETED",
            )
        )
        run_id = uuid.uuid4()
        db.add(
            WorkflowRun(
                run_id=run_id,
                loan_id=loan_id,
                thread_id=loan_id,
                model_snapshot_id="gemini-3.5-flash-lite",
                rule_pkg_ver="fnma-2026.1",
                status="RUNNING",
            )
        )
        db.commit()
        return str(run_id)
    finally:
        db.close()


def test_file_a_rule_gate_and_zero_staged_conditions():
    loan_id = "TEST-DOSSIER-FILE-A"
    mismo = {
        "borrower_full_name": "Sarah Jenkins",
        "stated_base_monthly_income": 12500.00,
        "stated_liquid_assets_total": 145000.00,
        "required_cash_to_close": 115000.00,
        "required_reserve_months": 2,
        "stated_monthly_housing_piti": 2850.00,
        "stated_monthly_non_housing_debts": 450.00,
    }
    run_id = _seed_loan_and_run(loan_id, mismo, tier=1)

    specialist_findings = {
        "BP-01": {
            "income": {
                "findings": [
                    {"field_name": "base_salary_monthly", "extracted_value": "12500.00"},
                    {"field_name": "ytd_gross", "extracted_value": "137500.00"},
                    {"field_name": "ytd_months_elapsed", "extracted_value": "11"},
                    {"field_name": "prior_w2_gross", "extracted_value": "150000.00"},
                ]
            },
            "asset": {
                "findings": [{"field_name": "total_verified_liquid_assets", "extracted_value": "145000.00"}],
                "structured_details": {"deposits": [], "bank_recurring_debits": [], "credit_report_liabilities": []},
            },
        }
    }

    audit = asyncio.run(execute_deterministic_rule_gate(loan_id, "BP-01", mismo, specialist_findings, run_id))
    assert len(audit) == 4
    dti = next(r for r in audit if r["formula_id"] == "FNMA_DTI_RESERVES_01")["outputs"]
    assert dti["back_end_dti_pct"] == 26.40
    assert dti["pass_fail"] is True

    staged, pdf_uri = assemble_dossier_and_stage_conditions(
        loan_id, {"run_id": run_id, "complexity_tier": 1, "mismo_payload": mismo}, audit
    )
    assert staged == []
    assert Path(pdf_uri).exists()

    db = SessionLocal()
    try:
        assert db.query(RuleAuditLog).filter(RuleAuditLog.loan_id == loan_id).count() == 4
        assert db.query(StagedCondition).filter(StagedCondition.loan_id == loan_id).count() == 0
    finally:
        db.close()


def test_file_b_rule_gate_stages_large_deposit_and_undisclosed_ach():
    loan_id = "TEST-DOSSIER-FILE-B"
    mismo = {
        "borrower_full_name": "Marcus Vance",
        "stated_base_monthly_income": 14000.00,
        "stated_liquid_assets_total": 152000.00,
        "required_cash_to_close": 148000.00,
        "required_reserve_months": 2,
        "stated_monthly_housing_piti": 3650.00,
        "stated_monthly_non_housing_debts": 620.00,
    }
    run_id = _seed_loan_and_run(loan_id, mismo, tier=2)

    specialist_findings = {
        "BP-01": {
            "income": {
                "findings": [
                    {"field_name": "base_salary_monthly", "extracted_value": "12000.00"},
                    {"field_name": "ytd_gross", "extracted_value": "132000.00"},
                    {"field_name": "ytd_months_elapsed", "extracted_value": "11"},
                    {"field_name": "prior_w2_gross", "extracted_value": "144000.00"},
                ]
            },
            "asset": {
                "findings": [{"field_name": "total_verified_liquid_assets", "extracted_value": "152000.00"}],
                "structured_details": {
                    "deposits": [
                        {
                            "date": "2026-10-18",
                            "amount": 7500.00,
                            "description": "Mobile Check Deposit",
                            "is_sourced": False,
                        }
                    ],
                    "bank_recurring_debits": [
                        {"merchant": "APEX AUTO FINANCE", "amount": 485.00, "frequency": "MONTHLY"}
                    ],
                    "credit_report_liabilities": [
                        {"creditor": "CHASE CARD SERVICES", "monthly_payment": 320.00}
                    ],
                },
            },
        }
    }

    audit = asyncio.run(execute_deterministic_rule_gate(loan_id, "BP-01", mismo, specialist_findings, run_id))
    assert len(audit) == 4
    dep = next(r for r in audit if r["formula_id"] == "FNMA_B3_4_2_02")["outputs"]
    assert dep["threshold_50pct"] == 6000.00
    assert dep["reserve_excess_covers_flag"] is False
    assert dep["stage_loe_large_deposit"] is True

    staged, pdf_uri = assemble_dossier_and_stage_conditions(
        loan_id, {"run_id": run_id, "complexity_tier": 2, "mismo_payload": mismo}, audit
    )
    codes = {c["condition_code"] for c in staged}
    assert codes == {"LOE_LARGE_DEPOSIT", "UNDISCLOSED_ACH_EXPLANATION"}
    assert all(c["status"] == "PENDING_REVIEW" for c in staged)
    assert Path(pdf_uri).exists()
