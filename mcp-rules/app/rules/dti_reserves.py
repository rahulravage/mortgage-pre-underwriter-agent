from decimal import Decimal, ROUND_HALF_UP

from pydantic import BaseModel, Field

TWO_PLACES = Decimal("0.01")
RULE_PKG_VER = "fnma-2026.1"


def _q2(val: Decimal) -> Decimal:
    return val.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


class DtiReservesRequest(BaseModel):
    loan_id: str
    qualifying_monthly_income: Decimal = Field(..., gt=0)
    housing_piti: Decimal = Field(..., gt=0)
    monthly_liabilities: Decimal = Field(default=Decimal("0.00"), ge=0)
    undisclosed_monthly_debt: Decimal = Field(default=Decimal("0.00"), ge=0)
    verified_liquid_assets: Decimal = Field(..., ge=0)
    cash_to_close: Decimal = Field(..., ge=0)
    required_reserve_months: Decimal = Field(default=Decimal("0.00"), ge=0)
    max_back_end_dti_pct: Decimal = Field(default=Decimal("45.00"), gt=0)


def calc_dti_and_reserves(req: DtiReservesRequest) -> dict:
    """
    Deterministic Front-End DTI, Back-End DTI, and Post-Closing Reserve Months Calculator.
    Zero LLM math; $0.01 / 0.01% Decimal precision.
    """
    front_end_dti_pct = _q2((req.housing_piti / req.qualifying_monthly_income) * Decimal("100"))
    total_monthly_obligations = _q2(
        req.housing_piti + req.monthly_liabilities + req.undisclosed_monthly_debt
    )
    back_end_dti_pct = _q2((total_monthly_obligations / req.qualifying_monthly_income) * Decimal("100"))

    net_post_closing_assets = _q2(req.verified_liquid_assets - req.cash_to_close)
    post_closing_reserve_months = _q2(net_post_closing_assets / req.housing_piti)

    pass_fail = (
        back_end_dti_pct <= req.max_back_end_dti_pct
        and post_closing_reserve_months >= req.required_reserve_months
        and net_post_closing_assets >= Decimal("0.00")
    )

    return {
        "loan_id": req.loan_id,
        "front_end_dti_pct": float(front_end_dti_pct),
        "back_end_dti_pct": float(back_end_dti_pct),
        "total_monthly_obligations": float(total_monthly_obligations),
        "net_post_closing_assets": float(net_post_closing_assets),
        "post_closing_reserve_months": float(post_closing_reserve_months),
        "pass_fail": pass_fail,
        "formula_id": "FNMA_DTI_RESERVES_01",
        "rule_pkg_ver": RULE_PKG_VER,
        "ecoa_rule_code": "ECOA_DTI_RESERVES_01",
    }
