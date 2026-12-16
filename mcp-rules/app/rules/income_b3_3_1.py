from decimal import Decimal, ROUND_HALF_UP

from pydantic import BaseModel, Field

TWO_PLACES = Decimal("0.01")
RULE_PKG_VER = "fnma-2026.1"


def _q2(val: Decimal) -> Decimal:
    return val.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


class QualifyingIncomeRequest(BaseModel):
    loan_id: str
    base_salary_monthly: Decimal = Field(..., ge=0)
    ytd_gross: Decimal = Field(..., ge=0)
    ytd_months_elapsed: Decimal = Field(..., gt=0, le=12)
    prior_w2_gross: Decimal = Field(..., ge=0)
    stated_monthly_income: Decimal | None = Field(default=None, ge=0)
    bonus_ytd: Decimal = Field(default=Decimal("0.00"), ge=0)
    prior_year_bonus: Decimal = Field(default=Decimal("0.00"), ge=0)
    paystub_variance_threshold_pct: Decimal = Field(default=Decimal("5.00"), ge=0)


def calc_qualifying_income_b3_3_1(req: QualifyingIncomeRequest) -> dict:
    """
    Deterministic Fannie Mae Selling Guide B3-3.1-01 General Income Calculator.
    Zero LLM math; $0.01 Decimal precision with ROUND_HALF_UP.
    """
    ytd_monthly_run_rate = _q2(req.ytd_gross / req.ytd_months_elapsed)
    prior_w2_monthly = _q2(req.prior_w2_gross / Decimal("12"))

    # Conservative base check: if YTD run-rate trails stated base salary beyond threshold, use YTD run-rate
    if req.base_salary_monthly > 0:
        ytd_gap_pct = _q2(
            ((req.base_salary_monthly - ytd_monthly_run_rate) / req.base_salary_monthly) * Decimal("100")
        )
    else:
        ytd_gap_pct = Decimal("0.00")

    if ytd_gap_pct > req.paystub_variance_threshold_pct and ytd_monthly_run_rate < req.base_salary_monthly:
        qualifying_base = ytd_monthly_run_rate
    else:
        qualifying_base = _q2(req.base_salary_monthly)

    # Conservative 24-month bonus averaging (Fannie Mae B3-3.1-03 / B3-3.1-01)
    qualifying_bonus = Decimal("0.00")
    if req.prior_year_bonus > 0 and req.bonus_ytd > 0:
        prior_bonus_mo = req.prior_year_bonus / Decimal("12")
        ytd_bonus_mo = req.bonus_ytd / req.ytd_months_elapsed
        two_year_avg = (req.prior_year_bonus + req.bonus_ytd) / (Decimal("12") + req.ytd_months_elapsed)
        # Declining trend uses lower YTD monthly average; stable/increasing uses 24-month average
        qualifying_bonus = _q2(ytd_bonus_mo if ytd_bonus_mo < prior_bonus_mo else two_year_avg)

    qualifying_monthly_income = _q2(qualifying_base + qualifying_bonus)

    # Compute variance against 1003 stated income if provided, else YTD vs base
    if req.stated_monthly_income is not None and qualifying_monthly_income > 0:
        variance_pct = _q2(
            (abs(req.stated_monthly_income - qualifying_monthly_income) / qualifying_monthly_income)
            * Decimal("100")
        )
    elif req.base_salary_monthly > 0:
        variance_pct = _q2(
            (abs(ytd_monthly_run_rate - req.base_salary_monthly) / req.base_salary_monthly) * Decimal("100")
        )
    else:
        variance_pct = Decimal("0.00")

    requires_income_loe = variance_pct > req.paystub_variance_threshold_pct

    return {
        "loan_id": req.loan_id,
        "qualifying_monthly_income": float(qualifying_monthly_income),
        "qualifying_base_monthly": float(qualifying_base),
        "qualifying_bonus_monthly": float(qualifying_bonus),
        "ytd_monthly_run_rate": float(ytd_monthly_run_rate),
        "prior_w2_monthly": float(prior_w2_monthly),
        "variance_pct": float(variance_pct),
        "requires_income_loe": requires_income_loe,
        "pass_fail": not requires_income_loe,
        "formula_id": "FNMA_B3_3_1_01",
        "rule_pkg_ver": RULE_PKG_VER,
        "ecoa_rule_code": "ECOA_INC_B3_3_1_01",
    }
