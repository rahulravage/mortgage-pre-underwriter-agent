import asyncio
import base64
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import json
import logging
import random
import time
from typing import Any

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

# Locked per-1M-token pricing constants for cost accounting (workflow_runs.cost_usd)
MODEL_PRICING_PER_1M: dict[str, tuple[Decimal, Decimal]] = {
    "gemini-3.5-flash-lite": (Decimal("0.10"), Decimal("0.40")),
    "gemini-3.5-flash": (Decimal("0.15"), Decimal("0.60")),
    "gemini-3.0-flash": (Decimal("0.15"), Decimal("0.60")),
    "gemini-2.5-flash": (Decimal("0.15"), Decimal("0.60")),
    "gemini-2.5-pro": (Decimal("1.25"), Decimal("10.00")),
}
DEFAULT_PRICING_PER_1M = (Decimal("0.15"), Decimal("0.60"))

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
VERTEX_EXPRESS_API_BASE = "https://aiplatform.googleapis.com/v1/publishers/google/models"


class LlmNotConfiguredError(RuntimeError):
    """Raised when LLM_API_KEY is not configured in environment."""


@dataclass
class LlmResult:
    data: dict[str, Any]
    tokens_in: int
    tokens_out: int
    cost_usd: Decimal
    model_snapshot_id: str
    latency_ms: int


def is_llm_configured() -> bool:
    key = (settings.llm_api_key or "").strip()
    return bool(key) and key not in ("your_api_key_here", "your_gemini_api_key_here")


def compute_cost_usd(model: str, tokens_in: int, tokens_out: int) -> Decimal:
    in_rate, out_rate = MODEL_PRICING_PER_1M.get(model, DEFAULT_PRICING_PER_1M)
    cost = (Decimal(tokens_in) / Decimal("1000000")) * in_rate + (
        Decimal(tokens_out) / Decimal("1000000")
    ) * out_rate
    return cost.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


async def call_gemini_json(
    prompt: str,
    system_instruction: str,
    model: str | None = None,
    image_png_bytes: bytes | None = None,
    timeout_seconds: float = 45.0,
) -> LlmResult:
    """
    Invoke pinned Gemini model with temperature=0.0 and strict JSON output.
    Uses x-goog-api-key header against Google AI Studio (generativelanguage.googleapis.com),
    with automatic fallback to Vertex AI Express Mode if an AQ.* key returns 403 on Studio.
    Implements Class-1 zero-token transport retries with jittered exponential backoff
    (2s, 4s, 8s, 12s) on HTTP 429/5xx, plus graceful fallback to `gemini-3.5-flash` if
    the primary model returns sustained 503/429 (skipping any 404 unavailable fallback).
    """
    if not is_llm_configured():
        raise LlmNotConfiguredError("LLM_API_KEY is not configured in environment.")

    api_key = settings.llm_api_key.strip()
    primary_model = model or settings.llm_fast_model_snapshot
    candidate_models = [primary_model]
    if primary_model != "gemini-3.5-flash":
        candidate_models.append("gemini-3.5-flash")

    candidate_bases = [GEMINI_API_BASE]
    if api_key.startswith("AQ."):
        candidate_bases.append(VERTEX_EXPRESS_API_BASE)

    parts: list[dict[str, Any]] = [{"text": prompt}]
    if image_png_bytes:
        parts.append(
            {
                "inlineData": {
                    "mimeType": "image/png",
                    "data": base64.b64encode(image_png_bytes).decode("ascii"),
                }
            }
        )

    payload: dict[str, Any] = {
        "systemInstruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
        },
    }

    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    }
    backoffs = [2.0, 4.0, 8.0, 12.0]
    last_exc: Exception | None = None
    body: dict[str, Any] | None = None
    model_id = primary_model
    start = time.monotonic()

    async with httpx.AsyncClient(timeout=timeout_seconds) as client:
        for model_idx, active_model in enumerate(candidate_models):
            model_id = active_model
            for base_idx, base_url in enumerate(candidate_bases):
                url = f"{base_url}/{active_model}:generateContent"
                for attempt in range(len(backoffs) + 1):
                    try:
                        resp = await client.post(url, headers=headers, json=payload)
                        if resp.status_code in (401, 403) and base_idx + 1 < len(candidate_bases):
                            logger.info(
                                "Gemini key got HTTP %s on %s; falling back to next endpoint",
                                resp.status_code,
                                base_url,
                            )
                            break
                        if resp.status_code == 404 and model_idx > 0:
                            logger.info("Fallback model %s unavailable (404); skipping", active_model)
                            break
                        if resp.status_code in (429, 500, 502, 503, 504):
                            last_exc = httpx.HTTPStatusError(
                                f"HTTP {resp.status_code} from {active_model}",
                                request=resp.request,
                                response=resp,
                            )
                            if attempt < len(backoffs):
                                delay = backoffs[attempt] + random.uniform(0.1, 0.7)
                                logger.warning(
                                    "Gemini transport HTTP %s on %s (attempt %d), retrying in %.1fs",
                                    resp.status_code,
                                    active_model,
                                    attempt + 1,
                                    delay,
                                )
                                await asyncio.sleep(delay)
                                continue
                            logger.warning(
                                "Gemini %s exhausted retries with HTTP %s; trying next fallback model if available",
                                active_model,
                                resp.status_code,
                            )
                            break
                        resp.raise_for_status()
                        body = resp.json()
                        break
                    except (httpx.TimeoutException, httpx.TransportError) as exc:
                        last_exc = exc
                        if attempt < len(backoffs):
                            await asyncio.sleep(backoffs[attempt])
                            continue
                        break
                if body is not None:
                    break
            if body is not None:
                break

    if body is None:
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("Gemini request failed across endpoints and fallback models")

    latency_ms = int((time.monotonic() - start) * 1000)

    candidates = body.get("candidates") or []
    if not candidates:
        raise ValueError(f"Gemini returned no candidates: {body}")

    text_parts = [
        p.get("text", "")
        for p in (candidates[0].get("content", {}).get("parts") or [])
        if "text" in p
    ]
    raw_json = "".join(text_parts).strip()
    if raw_json.startswith("```"):
        raw_json = raw_json.strip("`").removeprefix("json").strip()

    parsed = json.loads(raw_json)
    usage = body.get("usageMetadata") or {}
    tokens_in = int(usage.get("promptTokenCount") or 0)
    tokens_out = int(usage.get("candidatesTokenCount") or 0)
    cost_usd = compute_cost_usd(model_id, tokens_in, tokens_out)

    return LlmResult(
        data=parsed,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cost_usd=cost_usd,
        model_snapshot_id=model_id,
        latency_ms=latency_ms,
    )
