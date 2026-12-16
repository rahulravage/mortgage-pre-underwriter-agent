from datetime import datetime, timezone
from decimal import Decimal
import logging
from pathlib import Path
from typing import Any
import uuid

import fitz

from app.db.models import Loan, LoanDocument, RuleAuditLog, StagedCondition, WorkflowRun
from app.db.session import SessionLocal
from app.mcp_client import call_mcp_tool
from app.ocr.extractor import normalize_numeric

logger = logging.getLogger(__name__)

RULE_PKG_VER = "fnma-2026.1"
STORAGE_DIR = Path("/data/storage")


def _extract_num(findings: list[dict[str, Any]], field_name: str, default: float) -> float:
    for f in findings:
        if f.get("field_name") == field_name:
            val = normalize_numeric(str(f.get("extracted_value", "")))
            if val is not None:
                return float(val)
    return float(default)


async def execute_deterministic_rule_gate(
    loan_id: str,
    borrower_pair_id: str,
    mismo: dict[str, Any],
    specialist_findings: dict[str, Any],
    run_id: str | None = None,
) -> list[dict[str, Any]]:
    """
    US-12 / GR-01: Execute all 4 Fannie Mae calculators exclusively inside isolated mcp-rules
    using short-lived loan_id-scoped capability tokens, and persist immutable rule_audit_log rows.
    """
    bp_data = (specialist_findings or {}).get(borrower_pair_id) or {}
    inc_slice = bp_data.get("income") or {}
    ast_slice = bp_data.get("asset") or {}

    inc_findings = inc_slice.get("findings") or []
    ast_findings = ast_slice.get("findings") or []
    ast_details = ast_slice.get("structured_details") or {}

    stated_inc = float(mismo.get("stated_base_monthly_income") or 0.0)
    base_salary = _extract_num(inc_findings, "base_salary_monthly", stated_inc)
    ytd_months = _extract_num(inc_findings, "ytd_months_elapsed", 11.0)
    if ytd_months <= 0 or ytd_months > 12:
        ytd_months = 11.0
    ytd_gross = _extract_num(inc_findings, "ytd_gross", base_salary * ytd_months)
    prior_w2 = _extract_num(inc_findings, "prior_w2_gross", base_salary * 12.0)
    bonus_ytd = _extract_num(inc_findings, "bonus_ytd", 0.0)
    prior_bonus = _extract_num(inc_findings, "prior_year_bonus", 0.0)

    # 1. Fannie Mae B3-3.1-01 Qualifying Income
    inc_inputs = {
        "base_salary_monthly": base_salary,
        "ytd_gross": ytd_gross,
        "ytd_months_elapsed": ytd_months,
        "prior_w2_gross": prior_w2,
        "stated_monthly_income": stated_inc if stated_inc > 0 else None,
        "bonus_ytd": bonus_ytd,
        "prior_year_bonus": prior_bonus,
    }
    inc_out = await call_mcp_tool(loan_id, "calc_qualifying_income_b3_3_1", inc_inputs)
    qualifying_monthly_income = float(inc_out["qualifying_monthly_income"])

    # 2. Fannie Mae B3-4.2-02 Large Deposits + Reserve-Excess Check
    liquid_assets = _extract_num(
        ast_findings,
        "total_verified_liquid_assets",
        float(mismo.get("stated_liquid_assets_total") or 0.0),
    )
    cash_to_close = float(mismo.get("required_cash_to_close") or 0.0)
    housing_piti = float(mismo.get("stated_monthly_housing_piti") or 1.0)
    req_reserve_months = float(mismo.get("required_reserve_months") or 0.0)
    required_reserves_usd = round(req_reserve_months * housing_piti, 2)

    raw_deposits = ast_details.get("deposits") or []
    clean_deposits = []
    for d in raw_deposits:
        amt = normalize_numeric(str(d.get("amount", "")))
        if amt is not None and amt > 0:
            clean_deposits.append(
                {
                    "date": str(d.get("date") or "2026-10-01"),
                    "amount": float(amt),
                    "description": str(d.get("description") or "Deposit"),
                    "is_sourced": bool(d.get("is_sourced", False)),
                }
            )

    dep_inputs = {
        "qualifying_monthly_income": qualifying_monthly_income,
        "total_verified_liquid_assets": liquid_assets,
        "required_cash_to_close": cash_to_close,
        "required_reserves": required_reserves_usd,
        "deposits": clean_deposits,
    }
    dep_out = await call_mcp_tool(loan_id, "audit_large_deposits_b3_4_2", dep_inputs)

    # 3. Undisclosed Recurring ACH Debts
    raw_debits = ast_details.get("bank_recurring_debits") or []
    clean_debits = []
    for rd in raw_debits:
        amt = normalize_numeric(str(rd.get("amount", "")))
        if amt is not None and amt > 0:
            clean_debits.append(
                {
                    "merchant": str(rd.get("merchant") or "UNKNOWN"),
                    "amount": float(amt),
                    "frequency": str(rd.get("frequency") or "MONTHLY"),
                }
            )

    raw_liabs = ast_details.get("credit_report_liabilities") or []
    clean_liabs = []
    for cl in raw_liabs:
        amt = normalize_numeric(str(cl.get("monthly_payment", "")))
        if amt is not None and amt >= 0:
            clean_liabs.append(
                {
                    "creditor": str(cl.get("creditor") or "UNKNOWN"),
                    "monthly_payment": float(amt),
                }
            )

    ach_inputs = {
        "bank_recurring_debits": clean_debits,
        "credit_report_liabilities": clean_liabs,
    }
    ach_out = await call_mcp_tool(loan_id, "detect_undisclosed_ach_debts", ach_inputs)

    # 4. DTI & Post-Closing Reserves
    monthly_liabilities = float(mismo.get("stated_monthly_non_housing_debts") or 0.0)
    undisclosed_debt = float(ach_out.get("incremental_monthly_debt") or 0.0)

    dti_inputs = {
        "qualifying_monthly_income": qualifying_monthly_income,
        "housing_piti": housing_piti,
        "monthly_liabilities": monthly_liabilities,
        "undisclosed_monthly_debt": undisclosed_debt,
        "verified_liquid_assets": liquid_assets,
        "cash_to_close": cash_to_close,
        "required_reserve_months": req_reserve_months,
    }
    dti_out = await call_mcp_tool(loan_id, "calc_dti_and_reserves", dti_inputs)

    rule_pairs = [
        (inc_inputs, inc_out),
        (dep_inputs, dep_out),
        (ach_inputs, ach_out),
        (dti_inputs, dti_out),
    ]

    audit_entries: list[dict[str, Any]] = []
    db = SessionLocal()
    try:
        parsed_run_id = uuid.UUID(run_id) if run_id else None
        for r_in, r_out in rule_pairs:
            now_iso = datetime.now(timezone.utc).isoformat()
            row = RuleAuditLog(
                audit_id=uuid.uuid4(),
                loan_id=loan_id,
                run_id=parsed_run_id,
                formula_id=str(r_out["formula_id"]),
                rule_pkg_ver=str(r_out.get("rule_pkg_ver", RULE_PKG_VER)),
                inputs=r_in,
                outputs=r_out,
                pass_fail=bool(r_out["pass_fail"]),
                ecoa_rule_code=str(r_out["ecoa_rule_code"]),
            )
            db.add(row)
            audit_entries.append(
                {
                    "audit_id": str(row.audit_id),
                    "formula_id": row.formula_id,
                    "rule_pkg_ver": row.rule_pkg_ver,
                    "inputs": r_in,
                    "outputs": r_out,
                    "pass_fail": row.pass_fail,
                    "ecoa_rule_code": row.ecoa_rule_code,
                    "executed_at": now_iso,
                }
            )
        db.commit()
    finally:
        db.close()

    return audit_entries


def assemble_dossier_and_stage_conditions(
    loan_id: str,
    loan_context: dict[str, Any],
    rule_audit_log: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], str]:
    """
    US-12 / GR-05: Stage plain-language borrower LOEs strictly with status='PENDING_REVIEW'
    (never dispatched autonomously) and generate a Readiness Dossier PDF into shared storage.
    Clears prior LOE_LARGE_DEPOSIT cleanly (preserving audit history) if now sourced.
    """
    by_formula = {r["formula_id"]: r for r in rule_audit_log}
    dep_rule = (by_formula.get("FNMA_B3_4_2_02") or {}).get("outputs") or {}
    ach_rule = (by_formula.get("FNMA_UNDISCLOSED_DEBT_01") or {}).get("outputs") or {}
    inc_rule = (by_formula.get("FNMA_B3_3_1_01") or {}).get("outputs") or {}
    dti_rule = (by_formula.get("FNMA_DTI_RESERVES_01") or {}).get("outputs") or {}

    desired_conditions: dict[str, dict[str, str]] = {}

    if dep_rule.get("stage_loe_large_deposit"):
        flagged = dep_rule.get("flagged_deposits") or []
        dep_desc = ", ".join(
            f"${float(d['amount']):,.2f} on {d['date']} ({d['description']})" for d in flagged
        )
        desired_conditions["LOE_LARGE_DEPOSIT"] = {
            "title": "Large Unsourced Deposit Explanation (Fannie Mae B3-4.2-02)",
            "ecoa_rule_code": str(dep_rule.get("ecoa_rule_code", "ECOA_AST_B3_4_2_02")),
            "draft_loe_text": (
                f"Please provide a signed Letter of Explanation and supporting paper trail (e.g., bill of sale, "
                f"transfer receipt, or check copy) documenting the source of the following deposit(s) exceeding "
                f"50% of qualifying monthly income (${float(dep_rule.get('threshold_50pct', 0)):,.2f}): {dep_desc}."
            ),
        }

    if ach_rule.get("stage_ach_condition"):
        undisclosed = ach_rule.get("undisclosed_liabilities") or []
        ach_desc = ", ".join(f"{u['merchant']} (${float(u['amount']):,.2f}/mo)" for u in undisclosed)
        desired_conditions["UNDISCLOSED_ACH_EXPLANATION"] = {
            "title": "Undisclosed Recurring Monthly Obligation Explanation",
            "ecoa_rule_code": str(ach_rule.get("ecoa_rule_code", "ECOA_DEB_UNDISCLOSED_01")),
            "draft_loe_text": (
                f"Our bank statement review identified recurring monthly ACH payment(s) not reflected on the "
                f"credit report: {ach_desc}. Please provide a signed Letter of Explanation along with the most "
                f"recent statement showing current balance, monthly payment, and remaining term."
            ),
        }

    db = SessionLocal()
    try:
        existing_rows = (
            db.query(StagedCondition)
            .filter(StagedCondition.loan_id == loan_id)
            .all()
        )
        existing_by_code = {c.condition_code: c for c in existing_rows}

        # Find latest BORROWER_LOE doc if any (for cleared_by_doc_id audit linkage)
        loe_doc = (
            db.query(LoanDocument)
            .filter(LoanDocument.loan_id == loan_id, LoanDocument.doc_type == "BORROWER_LOE")
            .order_by(LoanDocument.uploaded_at.desc())
            .first()
        )

        # Upsert desired staged conditions as PENDING_REVIEW
        for code, spec in desired_conditions.items():
            if code in existing_by_code:
                row = existing_by_code[code]
                row.title = spec["title"]
                row.draft_loe_text = spec["draft_loe_text"]
                row.ecoa_rule_code = spec["ecoa_rule_code"]
                if row.status == "CLEARED":
                    row.status = "PENDING_REVIEW"
            else:
                db.add(
                    StagedCondition(
                        condition_id=uuid.uuid4(),
                        loan_id=loan_id,
                        condition_code=code,
                        title=spec["title"],
                        draft_loe_text=spec["draft_loe_text"],
                        ecoa_rule_code=spec["ecoa_rule_code"],
                        status="PENDING_REVIEW",
                    )
                )

        # Clear any previously staged condition that is no longer triggered (retain audit history!)
        for code, row in existing_by_code.items():
            if code not in desired_conditions and row.status in ("PENDING_REVIEW", "APPROVED_STAGED"):
                row.status = "CLEARED"
                if loe_doc:
                    row.cleared_by_doc_id = loe_doc.doc_id

        loan = db.get(Loan, loan_id)
        if loan:
            loan.status = "DOSSIER_READY"

        run_id = loan_context.get("run_id")
        if run_id:
            run = db.get(WorkflowRun, uuid.UUID(run_id))
            if run:
                run.status = "DOSSIER_READY"
                run.completed_at = datetime.now(timezone.utc)

        db.commit()

        final_rows = (
            db.query(StagedCondition)
            .filter(StagedCondition.loan_id == loan_id)
            .order_by(StagedCondition.created_at.asc())
            .all()
        )
        staged_list = [
            {
                "condition_id": str(c.condition_id),
                "condition_code": c.condition_code,
                "title": c.title,
                "draft_loe_text": c.draft_loe_text,
                "ecoa_rule_code": c.ecoa_rule_code,
                "status": c.status,
                "cleared_by_doc_id": str(c.cleared_by_doc_id) if c.cleared_by_doc_id else None,
            }
            for c in final_rows
        ]
    finally:
        db.close()

    # Generate downloadable Underwriting Readiness Dossier PDF
    out_dir = STORAGE_DIR / loan_id
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = out_dir / f"Readiness_Dossier_{loan_id}.pdf"
    _write_dossier_pdf(pdf_path, loan_id, loan_context, inc_rule, dep_rule, ach_rule, dti_rule, staged_list)

    return staged_list, str(pdf_path)


def _write_dossier_pdf(
    pdf_path: Path,
    loan_id: str,
    loan_context: dict[str, Any],
    inc_rule: dict[str, Any],
    dep_rule: dict[str, Any],
    ach_rule: dict[str, Any],
    dti_rule: dict[str, Any],
    staged_list: list[dict[str, Any]],
) -> None:
    mismo = loan_context.get("mismo_payload") or {}
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)
    y = 54
    lines = [
        f"UNDERWRITING READINESS DOSSIER (0%-TO-95% PACKAGING)",
        f"Loan ID: {loan_id}  |  Borrower: {mismo.get('borrower_full_name', 'N/A')}  |  Tier: {loan_context.get('complexity_tier')}",
        f"Rule Package: {RULE_PKG_VER}  |  Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        "-" * 82,
        "1. DETERMINISTIC AGENCY MATH SUMMARY (ZERO-LLM-MATH / MCP-RULES)",
        f"   Qualifying Monthly Income (B3-3.1-01): ${float(inc_rule.get('qualifying_monthly_income', 0)):,.2f}  (Variance: {inc_rule.get('variance_pct', 0)}%)",
        f"   Front-End DTI: {dti_rule.get('front_end_dti_pct', 0)}%   |   Back-End DTI: {dti_rule.get('back_end_dti_pct', 0)}%",
        f"   Post-Closing Reserves: {dti_rule.get('post_closing_reserve_months', 0)} months   |   Pass: {dti_rule.get('pass_fail')}",
        f"   Large Deposit 50% Threshold (B3-4.2-02): ${float(dep_rule.get('threshold_50pct', 0)):,.2f}   |   Flagged: {len(dep_rule.get('flagged_deposits') or [])}",
        f"   Undisclosed Recurring ACH Debt: ${float(ach_rule.get('incremental_monthly_debt', 0)):,.2f}/mo",
        "-" * 82,
        f"2. STAGED BORROWER CONDITIONS (PENDING HUMAN SUPERVISORY REVIEW): {len(staged_list)}",
    ]
    for c in staged_list:
        lines.append(f"   [{c['status']}] {c['condition_code']} ({c['ecoa_rule_code']}): {c['title']}")

    for idx, line in enumerate(lines):
        fontsize = 13 if idx == 0 else 10
        page.insert_text((48, y), line, fontsize=fontsize)
        y += 18 if idx == 0 else 15

    doc.save(str(pdf_path))
    doc.close()
