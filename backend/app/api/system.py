from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
import httpx
from pydantic import BaseModel, Field
import redis
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import Loan, SystemConfig, TransactionalOutbox, WebhookEvent
from app.db.session import get_db
from app.outbox.dispatcher import get_concurrency_meter_status

router = APIRouter(prefix="/api", tags=["system"])

EVAL_SCORECARD_PATH = Path("/data/storage/evals/latest_scorecard.json")
REDIS_SYS_TTL_SECONDS = 5


class SystemToggleRequest(BaseModel):
    enabled: bool
    actor_id: str = Field(default="risk_admin_01", min_length=1)
    reason: str | None = None


def _read_config_flag(db: Session, key: str) -> dict[str, Any]:
    row = db.get(SystemConfig, key)
    if not row or not isinstance(row.config_value, dict):
        return {
            "enabled": False,
            "updated_by": "system_default",
            "updated_at": None,
            "reason": None,
        }
    return {
        "enabled": bool(row.config_value.get("enabled", False)),
        "updated_by": row.updated_by,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "reason": row.config_value.get("reason"),
    }


def _upsert_config_flag(
    db: Session,
    key: str,
    enabled: bool,
    actor_id: str,
    reason: str | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    val = {"enabled": enabled, "reason": reason, "toggled_at": now.isoformat()}
    row = db.get(SystemConfig, key)
    if row is None:
        row = SystemConfig(
            config_key=key,
            config_value=val,
            updated_by=actor_id,
            updated_at=now,
        )
        db.add(row)
    else:
        row.config_value = val
        row.updated_by = actor_id
        row.updated_at = now
    db.commit()
    db.refresh(row)

    # Mirror to Redis with 5-second TTL per NFR-04 / kill-switch runbook
    try:
        r = redis.from_url(settings.redis_url, decode_responses=True)
        r.set(f"sys:{key}", "1" if enabled else "0", ex=REDIS_SYS_TTL_SECONDS)
        r.publish(
            "system_events",
            json.dumps(
                {
                    "config_key": key,
                    "enabled": enabled,
                    "actor_id": actor_id,
                    "reason": reason,
                    "timestamp": now.isoformat(),
                }
            ),
        )
    except Exception:
        pass

    return {
        "config_key": key,
        "enabled": enabled,
        "updated_by": actor_id,
        "updated_at": row.updated_at.isoformat() if row.updated_at else now.isoformat(),
        "reason": reason,
    }


@router.get("/system/status")
def get_system_status(db: Session = Depends(get_db)) -> dict[str, Any]:
    counts = dict(
        db.query(TransactionalOutbox.status, func.count(TransactionalOutbox.outbox_id))
        .group_by(TransactionalOutbox.status)
        .all()
    )
    return {
        "dark_shadow_mode": _read_config_flag(db, "dark_shadow_mode"),
        "kill_switch_enabled": _read_config_flag(db, "kill_switch_enabled"),
        "concurrency_meter": get_concurrency_meter_status(),
        "outbox_summary": {
            "PENDING": counts.get("PENDING", 0),
            "DISPATCHED": counts.get("DISPATCHED", 0),
            "RETRYING": counts.get("RETRYING", 0),
            "DLQ": counts.get("DLQ", 0),
        },
    }


@router.post("/system/shadow-mode")
def toggle_shadow_mode(req: SystemToggleRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    return _upsert_config_flag(
        db=db,
        key="dark_shadow_mode",
        enabled=req.enabled,
        actor_id=req.actor_id,
        reason=req.reason,
    )


@router.post("/system/kill-switch")
def toggle_kill_switch(req: SystemToggleRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    return _upsert_config_flag(
        db=db,
        key="kill_switch_enabled",
        enabled=req.enabled,
        actor_id=req.actor_id,
        reason=req.reason,
    )


@router.post("/system/reset-demo")
async def reset_demo_state(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Cleanly clear synthetic loans, webhooks, outbox rows, checkpoints, and Mock LOS state."""
    loans_deleted = db.query(Loan).delete(synchronize_session=False)
    webhooks_deleted = db.query(WebhookEvent).delete(synchronize_session=False)
    # Clear LangGraph PostgresSaver checkpoint tables if present
    for tbl in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
        try:
            db.execute(text(f"DELETE FROM {tbl}"))
        except Exception:
            db.rollback()
    db.commit()

    # Clear Redis webhook dedup keys
    try:
        r = redis.from_url(settings.redis_url, decode_responses=True)
        keys = list(r.scan_iter(match="webhook:dedup:*"))
        if keys:
            r.delete(*keys)
    except Exception:
        pass

    # Reset Mock LOS chaos & committed writebacks
    mock_los_reset = False
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(f"{settings.mock_los_url}/mock-los/reset")
            mock_los_reset = resp.status_code == 200
    except Exception:
        pass

    return {
        "status": "reset_complete",
        "loans_deleted": loans_deleted,
        "webhooks_deleted": webhooks_deleted,
        "mock_los_reset": mock_los_reset,
    }


@router.get("/evals/latest")
def get_latest_eval_scorecard() -> dict[str, Any]:
    if not EVAL_SCORECARD_PATH.exists():
        return {
            "available": False,
            "message": "No 25-file eval scorecard generated yet. Run pytest tests/evals/test_golden_suite.py.",
        }
    try:
        return {"available": True, **json.loads(EVAL_SCORECARD_PATH.read_text(encoding="utf-8"))}
    except Exception as exc:
        return {"available": False, "message": f"Failed to read scorecard: {exc}"}
