from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.auth import check_zero_llm_isolation, require_scoped_capability
from app.rules import (
    DtiReservesRequest,
    LargeDepositAuditRequest,
    OcrAnchorGuardRequest,
    QualifyingIncomeRequest,
    UndisclosedAchRequest,
    audit_large_deposits_b3_4_2,
    calc_dti_and_reserves,
    calc_qualifying_income_b3_3_1,
    detect_undisclosed_ach_debts,
    verify_ocr_anchor_guard,
)

RULE_PKG_VER = "fnma-2026.1"

REGISTERED_TOOLS = [
    {
        "tool_name": "ping_scoped_context",
        "endpoint": "/mcp/tools/ping_scoped_context",
        "status": "active",
        "description": "Verifies short-lived loan_id-scoped capability token and zero-LLM isolation.",
    },
    {
        "tool_name": "calc_qualifying_income_b3_3_1",
        "endpoint": "/mcp/tools/calc_qualifying_income_b3_3_1",
        "status": "active",
        "description": "Fannie Mae B3-3.1-01 deterministic qualifying monthly income calculator.",
    },
    {
        "tool_name": "audit_large_deposits_b3_4_2",
        "endpoint": "/mcp/tools/audit_large_deposits_b3_4_2",
        "status": "active",
        "description": "Fannie Mae B3-4.2-02 50% large-deposit & reserve-excess auditor.",
    },
    {
        "tool_name": "detect_undisclosed_ach_debts",
        "endpoint": "/mcp/tools/detect_undisclosed_ach_debts",
        "status": "active",
        "description": "Recurring bank ACH vs. credit report liability cross-check.",
    },
    {
        "tool_name": "calc_dti_and_reserves",
        "endpoint": "/mcp/tools/calc_dti_and_reserves",
        "status": "active",
        "description": "Front-end/back-end DTI and post-closing reserve months calculator.",
    },
    {
        "tool_name": "verify_ocr_anchor_guard",
        "endpoint": "/mcp/tools/verify_ocr_anchor_guard",
        "status": "active",
        "description": "Immutable OCR Anchor Guard verifying Attempt-2 numerical values.",
    },
]

app = FastAPI(
    title="Isolated Deterministic MCP Rules Server",
    version="0.1.0-mvp",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ScopedPingRequest(BaseModel):
    loan_id: str


@app.get("/healthz")
def healthz() -> dict:
    # Guardrail GR-01 / GR-06: verify zero LLM API keys exist in this isolated container
    isolated, found_keys = check_zero_llm_isolation()
    return {
        "status": "ok" if isolated else "policy_violation",
        "service": "mcp-rules",
        "version": "0.1.0-mvp",
        "rule_pkg_ver": RULE_PKG_VER,
        "zero_llm_isolation_verified": isolated,
        "forbidden_keys_detected": found_keys,
    }


@app.get("/mcp/tools")
def list_mcp_tools() -> dict:
    return {
        "rule_pkg_ver": RULE_PKG_VER,
        "auth_scheme": "HS256 loan_id-scoped capability token (Authorization: Bearer <token>)",
        "tools": REGISTERED_TOOLS,
    }


@app.post("/mcp/tools/ping_scoped_context")
def ping_scoped_context(
    req: ScopedPingRequest,
    claims: dict = Depends(require_scoped_capability("ping_scoped_context")),
) -> dict:
    isolated, _ = check_zero_llm_isolation()
    return {
        "ok": True,
        "loan_id": req.loan_id,
        "subject": claims.get("sub"),
        "authorized_tools": claims.get("tools"),
        "rule_pkg_ver": RULE_PKG_VER,
        "zero_llm_isolation_verified": isolated,
    }


@app.post("/mcp/tools/calc_qualifying_income_b3_3_1")
def tool_calc_qualifying_income(
    req: QualifyingIncomeRequest,
    _claims: dict = Depends(require_scoped_capability("calc_qualifying_income_b3_3_1")),
) -> dict:
    return calc_qualifying_income_b3_3_1(req)


@app.post("/mcp/tools/audit_large_deposits_b3_4_2")
def tool_audit_large_deposits(
    req: LargeDepositAuditRequest,
    _claims: dict = Depends(require_scoped_capability("audit_large_deposits_b3_4_2")),
) -> dict:
    return audit_large_deposits_b3_4_2(req)


@app.post("/mcp/tools/detect_undisclosed_ach_debts")
def tool_detect_undisclosed_ach(
    req: UndisclosedAchRequest,
    _claims: dict = Depends(require_scoped_capability("detect_undisclosed_ach_debts")),
) -> dict:
    return detect_undisclosed_ach_debts(req)


@app.post("/mcp/tools/calc_dti_and_reserves")
def tool_calc_dti_and_reserves(
    req: DtiReservesRequest,
    _claims: dict = Depends(require_scoped_capability("calc_dti_and_reserves")),
) -> dict:
    return calc_dti_and_reserves(req)


@app.post("/mcp/tools/verify_ocr_anchor_guard")
def tool_verify_ocr_anchor_guard(
    req: OcrAnchorGuardRequest,
    _claims: dict = Depends(require_scoped_capability("verify_ocr_anchor_guard")),
) -> dict:
    return verify_ocr_anchor_guard(req)
