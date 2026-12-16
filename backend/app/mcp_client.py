import base64
import hashlib
import hmac
import json
import time

import httpx

from app.config import settings


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def mint_mcp_capability_token(
    loan_id: str,
    tools: list[str],
    ttl_seconds: int = 120,
    sub: str = "backend-coordinator",
) -> str:
    """Mint a short-lived HS256 capability token accepted by mcp-rules (GR-06)."""
    now = int(time.time())
    header = {"alg": "HS256", "typ": "MCP-CAP"}
    payload = {
        "sub": sub,
        "loan_id": loan_id,
        "tools": tools,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    secret = settings.mcp_capability_secret.encode("utf-8")
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(secret, signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


async def call_mcp_tool(loan_id: str, tool_name: str, payload: dict) -> dict:
    """Invoke a deterministic tool on mcp-rules with a short-lived loan_id-scoped token."""
    token = mint_mcp_capability_token(loan_id=loan_id, tools=[tool_name])
    body = {"loan_id": loan_id, **payload}
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            f"{settings.mcp_rules_url}/mcp/tools/{tool_name}",
            json=body,
            headers={"Authorization": f"Bearer {token}"},
        )
        resp.raise_for_status()
        return resp.json()
