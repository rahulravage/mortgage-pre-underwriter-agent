import base64
import hashlib
import hmac
import json
import os
import time
from typing import Any

from fastapi import HTTPException, Request, status

FORBIDDEN_LLM_ENV_VARS = (
    "LLM_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "ANTHROPIC_API_KEY",
    "AZURE_OPENAI_API_KEY",
)

MAX_TOKEN_TTL_SECONDS = 300


def get_capability_secret() -> str:
    return os.environ.get("MCP_CAPABILITY_SECRET", "dev_mcp_token_secret_change_me")


def check_zero_llm_isolation() -> tuple[bool, list[str]]:
    present = [k for k in FORBIDDEN_LLM_ENV_VARS if os.environ.get(k)]
    return (len(present) == 0, present)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * ((4 - len(segment) % 4) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def mint_capability_token(
    loan_id: str,
    tools: list[str],
    ttl_seconds: int = 120,
    secret: str | None = None,
    sub: str = "coordinator",
) -> str:
    """Mint a short-lived HS256 capability token scoped to a single loan_id and tool list."""
    now = int(time.time())
    header = {"alg": "HS256", "typ": "MCP-CAP"}
    payload = {
        "sub": sub,
        "loan_id": loan_id,
        "tools": tools,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    signing_secret = (secret or get_capability_secret()).encode("utf-8")
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(signing_secret, signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


def decode_and_verify_token(
    token: str,
    expected_loan_id: str,
    required_tool: str,
    secret: str | None = None,
) -> dict[str, Any]:
    """Verify HS256 signature, short-lived TTL, loan_id binding, and tool scope."""
    parts = token.split(".")
    if len(parts) != 3:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Malformed MCP capability token",
        )

    header_b64, payload_b64, sig_b64 = parts
    signing_secret = (secret or get_capability_secret()).encode("utf-8")
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = _b64url_encode(hmac.new(signing_secret, signing_input, hashlib.sha256).digest())

    if not hmac.compare_digest(sig_b64, expected_sig):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid MCP capability token signature",
        )

    try:
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Unreadable MCP capability token payload: {exc}",
        ) from exc

    now = int(time.time())
    iat = int(payload.get("iat", 0))
    exp = int(payload.get("exp", 0))
    if exp <= now:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Expired MCP capability token",
        )
    if (exp - iat) > MAX_TOKEN_TTL_SECONDS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"MCP capability token TTL exceeds maximum {MAX_TOKEN_TTL_SECONDS}s",
        )

    token_loan_id = payload.get("loan_id")
    if not token_loan_id or token_loan_id != expected_loan_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="MCP capability token loan_id mismatch (cross-loan access denied)",
        )

    allowed_tools = payload.get("tools") or []
    if "*" not in allowed_tools and required_tool not in allowed_tools:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"MCP capability token does not authorize tool '{required_tool}'",
        )

    return payload


def extract_bearer_token(request: Request) -> str:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[len("Bearer ") :].strip()
        if token:
            return token
    alt = request.headers.get("X-MCP-Capability-Token", "").strip()
    if alt:
        return alt
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Missing MCP capability token (Authorization: Bearer <token>)",
    )


def require_scoped_capability(required_tool: str):
    """FastAPI dependency enforcing GR-06 loan_id & tool-scoped capability auth."""

    async def _dependency(request: Request) -> dict[str, Any]:
        token = extract_bearer_token(request)
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid JSON request body: {exc}",
            ) from exc

        loan_id = body.get("loan_id") if isinstance(body, dict) else None
        if not loan_id or not isinstance(loan_id, str):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Request body must include string 'loan_id' matching capability token",
            )
        return decode_and_verify_token(token, expected_loan_id=loan_id, required_tool=required_tool)

    return _dependency
