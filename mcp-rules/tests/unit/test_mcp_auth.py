import os

from fastapi.testclient import TestClient

from app.auth import FORBIDDEN_LLM_ENV_VARS, mint_capability_token
from app.main import app

client = TestClient(app)


def test_zero_llm_api_keys_in_environment():
    for key in FORBIDDEN_LLM_ENV_VARS:
        assert not os.environ.get(key), f"Forbidden LLM credential {key} found in mcp-rules!"

    resp = client.get("/healthz")
    assert resp.status_code == 200
    data = resp.json()
    assert data["zero_llm_isolation_verified"] is True
    assert data["forbidden_keys_detected"] == []


def test_missing_token_returns_403():
    resp = client.post("/mcp/tools/ping_scoped_context", json={"loan_id": "LN-2026-0001A"})
    assert resp.status_code == 403


def test_invalid_signature_returns_403():
    token = mint_capability_token(
        loan_id="LN-2026-0001A",
        tools=["ping_scoped_context"],
        secret="wrong_secret",
    )
    resp = client.post(
        "/mcp/tools/ping_scoped_context",
        json={"loan_id": "LN-2026-0001A"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403


def test_expired_token_returns_403():
    token = mint_capability_token(
        loan_id="LN-2026-0001A",
        tools=["ping_scoped_context"],
        ttl_seconds=-5,
    )
    resp = client.post(
        "/mcp/tools/ping_scoped_context",
        json={"loan_id": "LN-2026-0001A"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403


def test_excessive_ttl_returns_403():
    token = mint_capability_token(
        loan_id="LN-2026-0001A",
        tools=["ping_scoped_context"],
        ttl_seconds=3600,
    )
    resp = client.post(
        "/mcp/tools/ping_scoped_context",
        json={"loan_id": "LN-2026-0001A"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403


def test_cross_loan_token_replay_returns_403():
    token = mint_capability_token(
        loan_id="LN-2026-0001A",
        tools=["ping_scoped_context"],
    )
    resp = client.post(
        "/mcp/tools/ping_scoped_context",
        json={"loan_id": "LN-2026-0002B"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403


def test_unauthorized_tool_scope_returns_403():
    token = mint_capability_token(
        loan_id="LN-2026-0001A",
        tools=["calc_dti_and_reserves"],
    )
    resp = client.post(
        "/mcp/tools/ping_scoped_context",
        json={"loan_id": "LN-2026-0001A"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403


def test_valid_scoped_token_returns_200():
    token = mint_capability_token(
        loan_id="LN-2026-0001A",
        tools=["ping_scoped_context"],
    )
    resp = client.post(
        "/mcp/tools/ping_scoped_context",
        json={"loan_id": "LN-2026-0001A"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["loan_id"] == "LN-2026-0001A"
    assert body["zero_llm_isolation_verified"] is True
