from fastapi.testclient import TestClient

from app.auth import mint_capability_token
from app.main import app

client = TestClient(app)


def _auth_headers(loan_id: str, tool: str) -> dict[str, str]:
    token = mint_capability_token(loan_id=loan_id, tools=[tool])
    return {"Authorization": f"Bearer {token}"}


def test_file_a_income_and_dti_exact_parity():
    loan_id = "LN-2026-0001A"

    inc_resp = client.post(
        "/mcp/tools/calc_qualifying_income_b3_3_1",
        json={
            "loan_id": loan_id,
            "base_salary_monthly": 12500.00,
            "ytd_gross": 137500.00,
            "ytd_months_elapsed": 11,
            "prior_w2_gross": 150000.00,
            "stated_monthly_income": 12500.00,
        },
        headers=_auth_headers(loan_id, "calc_qualifying_income_b3_3_1"),
    )
    assert inc_resp.status_code == 200
    inc = inc_resp.json()
    assert inc["qualifying_monthly_income"] == 12500.00
    assert inc["variance_pct"] == 0.0
    assert inc["requires_income_loe"] is False
    assert inc["formula_id"] == "FNMA_B3_3_1_01"
    assert inc["ecoa_rule_code"] == "ECOA_INC_B3_3_1_01"

    dti_resp = client.post(
        "/mcp/tools/calc_dti_and_reserves",
        json={
            "loan_id": loan_id,
            "qualifying_monthly_income": 12500.00,
            "housing_piti": 2850.00,
            "monthly_liabilities": 450.00,
            "undisclosed_monthly_debt": 0.00,
            "verified_liquid_assets": 145000.00,
            "cash_to_close": 115000.00,
            "required_reserve_months": 2,
        },
        headers=_auth_headers(loan_id, "calc_dti_and_reserves"),
    )
    assert dti_resp.status_code == 200
    dti = dti_resp.json()
    assert dti["front_end_dti_pct"] == 22.80
    assert dti["back_end_dti_pct"] == 26.40
    assert dti["post_closing_reserve_months"] == 10.53
    assert dti["pass_fail"] is True
    assert dti["formula_id"] == "FNMA_DTI_RESERVES_01"
    assert dti["ecoa_rule_code"] == "ECOA_DTI_RESERVES_01"


def test_file_b_income_gap_large_deposit_and_hidden_ach():
    loan_id = "LN-2026-0002B"

    # 1. Stated $14,000 vs verified $12,000 base
    inc_resp = client.post(
        "/mcp/tools/calc_qualifying_income_b3_3_1",
        json={
            "loan_id": loan_id,
            "base_salary_monthly": 12000.00,
            "ytd_gross": 132000.00,
            "ytd_months_elapsed": 11,
            "prior_w2_gross": 144000.00,
            "stated_monthly_income": 14000.00,
        },
        headers=_auth_headers(loan_id, "calc_qualifying_income_b3_3_1"),
    )
    assert inc_resp.status_code == 200
    inc = inc_resp.json()
    assert inc["qualifying_monthly_income"] == 12000.00
    assert inc["variance_pct"] == 16.67
    assert inc["requires_income_loe"] is True

    # 2. B3-4.2-02 Large Deposit: $7,500 > $6,000 (50% of $12,000), reserve-excess fails
    dep_resp = client.post(
        "/mcp/tools/audit_large_deposits_b3_4_2",
        json={
            "loan_id": loan_id,
            "qualifying_monthly_income": 12000.00,
            "total_verified_liquid_assets": 152000.00,
            "required_cash_to_close": 148000.00,
            "required_reserves": 7300.00,
            "deposits": [
                {
                    "date": "2026-10-18",
                    "amount": 7500.00,
                    "description": "Mobile Check Deposit",
                    "is_sourced": False,
                }
            ],
        },
        headers=_auth_headers(loan_id, "audit_large_deposits_b3_4_2"),
    )
    assert dep_resp.status_code == 200
    dep = dep_resp.json()
    assert dep["threshold_50pct"] == 6000.00
    assert len(dep["flagged_deposits"]) == 1
    assert dep["reserve_excess_covers_flag"] is False
    assert dep["stage_loe_large_deposit"] is True
    assert dep["formula_id"] == "FNMA_B3_4_2_02"
    assert dep["ecoa_rule_code"] == "ECOA_AST_B3_4_2_02"

    # 3. Undisclosed ACH: APEX AUTO FINANCE $485/mo not on credit report
    ach_resp = client.post(
        "/mcp/tools/detect_undisclosed_ach_debts",
        json={
            "loan_id": loan_id,
            "bank_recurring_debits": [
                {"merchant": "APEX AUTO FINANCE", "amount": 485.00, "frequency": "MONTHLY"},
                {"merchant": "CHASE CARD SERVICES", "amount": 320.00, "frequency": "MONTHLY"},
            ],
            "credit_report_liabilities": [
                {"creditor": "CHASE CARD SERVICES", "monthly_payment": 320.00},
                {"creditor": "AMEX PERSONAL", "monthly_payment": 300.00},
            ],
        },
        headers=_auth_headers(loan_id, "detect_undisclosed_ach_debts"),
    )
    assert ach_resp.status_code == 200
    ach = ach_resp.json()
    assert len(ach["undisclosed_liabilities"]) == 1
    assert ach["undisclosed_liabilities"][0]["merchant"] == "APEX AUTO FINANCE"
    assert ach["incremental_monthly_debt"] == 485.00
    assert ach["stage_ach_condition"] is True
    assert ach["formula_id"] == "FNMA_UNDISCLOSED_DEBT_01"
    assert ach["ecoa_rule_code"] == "ECOA_DEB_UNDISCLOSED_01"


def test_b3_4_2_reserve_excess_covers_unsourced_deposit():
    loan_id = "LN-2026-EXCESS"
    resp = client.post(
        "/mcp/tools/audit_large_deposits_b3_4_2",
        json={
            "loan_id": loan_id,
            "qualifying_monthly_income": 12000.00,
            "total_verified_liquid_assets": 220000.00,
            "required_cash_to_close": 148000.00,
            "required_reserves": 7300.00,
            "deposits": [
                {
                    "date": "2026-10-18",
                    "amount": 7500.00,
                    "description": "Mobile Check Deposit",
                    "is_sourced": False,
                }
            ],
        },
        headers=_auth_headers(loan_id, "audit_large_deposits_b3_4_2"),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["reserve_excess_covers_flag"] is True
    assert body["stage_loe_large_deposit"] is False
    assert body["pass_fail"] is True


def test_file_b_delta_resume_clears_sourced_deposit():
    loan_id = "LN-2026-0002B"
    resp = client.post(
        "/mcp/tools/audit_large_deposits_b3_4_2",
        json={
            "loan_id": loan_id,
            "qualifying_monthly_income": 12000.00,
            "total_verified_liquid_assets": 152000.00,
            "required_cash_to_close": 148000.00,
            "required_reserves": 7300.00,
            "deposits": [
                {
                    "date": "2026-10-18",
                    "amount": 7500.00,
                    "description": "Mobile Check Deposit (Bill of Sale Verified)",
                    "is_sourced": True,
                }
            ],
        },
        headers=_auth_headers(loan_id, "audit_large_deposits_b3_4_2"),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["flagged_deposits"] == []
    assert body["stage_loe_large_deposit"] is False
    assert body["pass_fail"] is True


def test_ocr_anchor_guard_accepts_exact_normalized_match():
    loan_id = "LN-2026-0003C"
    resp = client.post(
        "/mcp/tools/verify_ocr_anchor_guard",
        json={
            "loan_id": loan_id,
            "proposed_numeric_value": 128450.00,
            "ocr_span_id": "span-001",
            "ocr_raw_text": "$128,450.00",
        },
        headers=_auth_headers(loan_id, "verify_ocr_anchor_guard"),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["anchored"] is True
    assert body["normalized_proposed"] == "128450.00"
    assert body["normalized_ocr"] == "128450.00"
    assert body["action"] == "ACCEPT"


def test_ocr_anchor_guard_accepts_file_c_paystub_line_and_negative_parens():
    loan_id = "LN-2026-0003C"
    resp1 = client.post(
        "/mcp/tools/verify_ocr_anchor_guard",
        json={
            "loan_id": loan_id,
            "proposed_numeric_value": "10850.00",
            "ocr_span_id": "span-file-c-gross",
            "ocr_raw_text": "Gross Pay (Monthly): $10,850.00",
        },
        headers=_auth_headers(loan_id, "verify_ocr_anchor_guard"),
    )
    assert resp1.status_code == 200
    assert resp1.json()["action"] == "ACCEPT"

    resp2 = client.post(
        "/mcp/tools/verify_ocr_anchor_guard",
        json={
            "loan_id": loan_id,
            "proposed_numeric_value": -485.00,
            "ocr_span_id": "span-ach-neg",
            "ocr_raw_text": "APEX AUTO FINANCE ($485.00)",
        },
        headers=_auth_headers(loan_id, "verify_ocr_anchor_guard"),
    )
    assert resp2.status_code == 200
    assert resp2.json()["action"] == "ACCEPT"


def test_ocr_anchor_guard_short_circuits_fabricated_value():
    loan_id = "LN-2026-0003C"
    resp = client.post(
        "/mcp/tools/verify_ocr_anchor_guard",
        json={
            "loan_id": loan_id,
            "proposed_numeric_value": 129000.00,
            "ocr_span_id": "span-001",
            "ocr_raw_text": "$128,450.00",
        },
        headers=_auth_headers(loan_id, "verify_ocr_anchor_guard"),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["anchored"] is False
    assert body["normalized_proposed"] == "129000.00"
    assert body["normalized_ocr"] == "128450.00"
    assert body["action"] == "SHORT_CIRCUIT_HUMAN"

