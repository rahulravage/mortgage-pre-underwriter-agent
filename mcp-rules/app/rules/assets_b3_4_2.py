from decimal import Decimal, ROUND_HALF_UP
import re

from pydantic import BaseModel, Field

TWO_PLACES = Decimal("0.01")
RULE_PKG_VER = "fnma-2026.1"


def _q2(val: Decimal) -> Decimal:
    return val.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _normalize_name_tokens(name: str) -> set[str]:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", name.lower())
    stop = {"inc", "llc", "corp", "co", "ach", "debit", "payment", "pmt", "auto", "loan", "bank"}
    tokens = {t for t in cleaned.split() if len(t) >= 3 and t not in stop}
    return tokens or {t for t in cleaned.split() if len(t) >= 2}


class DepositItem(BaseModel):
    date: str
    amount: Decimal = Field(..., ge=0)
    description: str
    is_sourced: bool = False


class LargeDepositAuditRequest(BaseModel):
    loan_id: str
    qualifying_monthly_income: Decimal = Field(..., gt=0)
    total_verified_liquid_assets: Decimal = Field(..., ge=0)
    required_cash_to_close: Decimal = Field(..., ge=0)
    required_reserves: Decimal = Field(default=Decimal("0.00"), ge=0)
    deposits: list[DepositItem] = Field(default_factory=list)


def audit_large_deposits_b3_4_2(req: LargeDepositAuditRequest) -> dict:
    """
    Deterministic Fannie Mae Selling Guide B3-4.2-02 Large Deposit & Reserve-Excess Auditor.
    Flags unsourced deposits > 50% of qualifying monthly income, then checks whether
    deducting unsourced deposits still leaves sufficient cash-to-close + required reserves.
    """
    threshold_50pct = _q2(req.qualifying_monthly_income * Decimal("0.50"))

    flagged = [
        {
            "date": d.date,
            "amount": float(_q2(d.amount)),
            "description": d.description,
            "is_sourced": d.is_sourced,
        }
        for d in req.deposits
        if d.amount > threshold_50pct and not d.is_sourced
    ]

    unsourced_total = _q2(sum((d.amount for d in req.deposits if d.amount > threshold_50pct and not d.is_sourced), Decimal("0.00")))
    assets_after_deduction = _q2(req.total_verified_liquid_assets - unsourced_total)
    total_required_funds = _q2(req.required_cash_to_close + req.required_reserves)

    reserve_excess_covers_flag = (len(flagged) > 0) and (assets_after_deduction >= total_required_funds)
    stage_loe_large_deposit = (len(flagged) > 0) and (not reserve_excess_covers_flag)

    return {
        "loan_id": req.loan_id,
        "threshold_50pct": float(threshold_50pct),
        "flagged_deposits": flagged,
        "unsourced_total": float(unsourced_total),
        "assets_after_deduction": float(assets_after_deduction),
        "total_required_funds": float(total_required_funds),
        "reserve_excess_covers_flag": reserve_excess_covers_flag,
        "stage_loe_large_deposit": stage_loe_large_deposit,
        "pass_fail": not stage_loe_large_deposit,
        "formula_id": "FNMA_B3_4_2_02",
        "rule_pkg_ver": RULE_PKG_VER,
        "ecoa_rule_code": "ECOA_AST_B3_4_2_02",
    }


class RecurringDebit(BaseModel):
    merchant: str
    amount: Decimal = Field(..., gt=0)
    frequency: str = "MONTHLY"


class CreditLiability(BaseModel):
    creditor: str
    monthly_payment: Decimal = Field(..., ge=0)


class UndisclosedAchRequest(BaseModel):
    loan_id: str
    bank_recurring_debits: list[RecurringDebit] = Field(default_factory=list)
    credit_report_liabilities: list[CreditLiability] = Field(default_factory=list)
    amount_tolerance_usd: Decimal = Field(default=Decimal("5.00"), ge=0)


def detect_undisclosed_ach_debts(req: UndisclosedAchRequest) -> dict:
    """
    Deterministic cross-check of recurring bank ACH debits against credit report liabilities.
    Flags any recurring monthly debit not matched by creditor name + payment amount.
    """
    undisclosed = []
    incremental_total = Decimal("0.00")

    for debit in req.bank_recurring_debits:
        debit_tokens = _normalize_name_tokens(debit.merchant)
        matched = False
        for liab in req.credit_report_liabilities:
            liab_tokens = _normalize_name_tokens(liab.creditor)
            name_overlap = bool(debit_tokens & liab_tokens)
            amt_match = abs(debit.amount - liab.monthly_payment) <= req.amount_tolerance_usd
            if name_overlap and amt_match:
                matched = True
                break

        if not matched:
            undisclosed.append(
                {
                    "merchant": debit.merchant,
                    "amount": float(_q2(debit.amount)),
                    "frequency": debit.frequency,
                }
            )
            incremental_total += debit.amount

    incremental_total = _q2(incremental_total)
    stage_ach_condition = len(undisclosed) > 0

    return {
        "loan_id": req.loan_id,
        "undisclosed_liabilities": undisclosed,
        "incremental_monthly_debt": float(incremental_total),
        "stage_ach_condition": stage_ach_condition,
        "pass_fail": not stage_ach_condition,
        "formula_id": "FNMA_UNDISCLOSED_DEBT_01",
        "rule_pkg_ver": RULE_PKG_VER,
        "ecoa_rule_code": "ECOA_DEB_UNDISCLOSED_01",
    }
