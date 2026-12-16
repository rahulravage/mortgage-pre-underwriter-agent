import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import httpx
import redis
from sqlalchemy import inspect, text

from app.api.loans import router as loans_router
from app.api.system import router as system_router
from app.config import settings
from app.db.session import engine
from app.graph.router import router as workflow_router
from app.ocr.router import router as ocr_router
from app.outbox.dispatcher import outbox_background_loop
from app.outbox.router import router as outbox_router
from app.webhooks.router import router as webhooks_router

EXPECTED_TABLES = {
    "loans",
    "loan_documents",
    "ocr_spans",
    "workflow_runs",
    "specialist_findings",
    "rule_audit_log",
    "staged_conditions",
    "human_overrides",
    "transactional_outbox",
    "webhook_events",
    "system_config",
}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    stop_event = asyncio.Event()
    task = asyncio.create_task(outbox_background_loop(stop_event, poll_interval=2.0))
    try:
        yield
    finally:
        stop_event.set()
        try:
            await asyncio.wait_for(task, timeout=3.0)
        except Exception:
            task.cancel()


app = FastAPI(
    title="Mortgage Pre-Underwriter Agent API",
    version="0.1.0-mvp",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(webhooks_router)
app.include_router(ocr_router)
app.include_router(workflow_router)
app.include_router(loans_router)
app.include_router(outbox_router)
app.include_router(system_router)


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
    checks: dict[str, object] = {}
    all_ok = True

    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            existing = set(inspect(conn).get_table_names())
        missing = sorted(EXPECTED_TABLES - existing)
        if missing:
            checks["postgres"] = f"missing_tables: {missing}"
            all_ok = False
        else:
            checks["postgres"] = {"status": "ok", "tables_verified": len(EXPECTED_TABLES)}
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
