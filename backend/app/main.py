from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import httpx
import psycopg
import redis

from app.config import settings

app = FastAPI(
    title="Mortgage Pre-Underwriter Agent API",
    version="0.1.0-mvp",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/healthz")
def healthz() -> dict:
    return {
        "status": "ok",
        "service": "backend",
        "version": "0.1.0-mvp",
        "fast_model_pin": settings.llm_fast_model_snapshot,
        "frontier_model_pin": settings.llm_frontier_model_snapshot,
    }


@app.get("/readyz")
async def readyz() -> JSONResponse:
    checks: dict[str, str] = {}
    all_ok = True

    try:
        with psycopg.connect(settings.database_url, connect_timeout=3) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        checks["postgres"] = "ok"
    except Exception as exc:
        checks["postgres"] = f"error: {exc}"
        all_ok = False

    try:
        r = redis.from_url(settings.redis_url, socket_connect_timeout=3)
        r.ping()
        checks["redis"] = "ok"
    except Exception as exc:
        checks["redis"] = f"error: {exc}"
        all_ok = False

    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{settings.mcp_rules_url}/healthz")
            resp.raise_for_status()
        checks["mcp_rules"] = "ok"
    except Exception as exc:
        checks["mcp_rules"] = f"error: {exc}"
        all_ok = False

    return JSONResponse(
        status_code=200 if all_ok else 503,
        content={"status": "ready" if all_ok else "degraded", "checks": checks},
    )
