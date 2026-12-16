import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
import math
from typing import Any

import httpx
import redis
from sqlalchemy import or_

from app.config import settings
from app.db.models import SystemConfig, TransactionalOutbox
from app.db.session import SessionLocal
from app.mcp_client import mint_mcp_capability_token

logger = logging.getLogger(__name__)

REDIS_CONCURRENCY_REMAINING_KEY = "los:concurrency:remaining"
REDIS_CONCURRENCY_HEADROOM_KEY = "los:concurrency:headroom_pct"
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BASE_BACKOFF_SECONDS = 2.0


def _min_reserved_slots() -> int:
    pool_max = max(1, int(settings.los_concurrency_pool_max))
    soft_cap_pct = max(1, min(99, int(settings.los_concurrency_soft_cap_pct)))
    # Reserve >= (100 - soft_cap_pct)% of pool for interactive human LOS users (e.g. 6 of 30)
    return max(1, math.ceil(pool_max * (100 - soft_cap_pct) / 100.0))


def _update_concurrency_meter(remaining: int) -> dict[str, Any]:
    pool_max = max(1, int(settings.los_concurrency_pool_max))
    rem = max(0, min(pool_max, int(remaining)))
    headroom_pct = round((rem / pool_max) * 100.0, 2)
    utilization_pct = round(((pool_max - rem) / pool_max) * 100.0, 2)
    try:
        r = redis.from_url(settings.redis_url, decode_responses=True)
        r.set(REDIS_CONCURRENCY_REMAINING_KEY, str(rem), ex=60)
        r.set(REDIS_CONCURRENCY_HEADROOM_KEY, str(headroom_pct), ex=60)
    except Exception as exc:
        logger.warning("Redis concurrency meter write skipped: %s", exc)
    return {
        "pool_max": pool_max,
        "remaining": rem,
        "min_reserved": _min_reserved_slots(),
        "headroom_pct": headroom_pct,
        "utilization_pct": utilization_pct,
        "throttled": rem < _min_reserved_slots(),
    }


def get_concurrency_meter_status() -> dict[str, Any]:
    pool_max = max(1, int(settings.los_concurrency_pool_max))
    rem = pool_max
    try:
        r = redis.from_url(settings.redis_url, decode_responses=True)
        raw = r.get(REDIS_CONCURRENCY_REMAINING_KEY)
        if raw is not None:
            rem = int(raw)
    except Exception:
        pass
    return _update_concurrency_meter(rem)


async def _refresh_concurrency_from_los() -> dict[str, Any]:
    """Read live concurrency remaining from Mock LOS state endpoint (simulating LOS telemetry)."""
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{settings.mock_los_url}/mock-los/state")
            if resp.status_code == 200:
                chaos = (resp.json() or {}).get("chaos_state") or {}
                if "concurrency_remaining" in chaos:
                    return _update_concurrency_meter(int(chaos["concurrency_remaining"]))
    except Exception as exc:
        logger.debug("Could not refresh Mock LOS concurrency state: %s", exc)
    return get_concurrency_meter_status()


def _system_flag_enabled(db, key: str) -> bool:
    row = db.get(SystemConfig, key)
    if not row or not isinstance(row.config_value, dict):
        return False
    return bool(row.config_value.get("enabled", False))


def _publish_outbox_event(loan_id: str, status: str, detail: dict[str, Any]) -> None:
    try:
        r = redis.from_url(settings.redis_url, decode_responses=True)
        r.publish(
            f"loan_events:{loan_id}",
            json.dumps(
                {
                    "loan_id": loan_id,
                    "node": "outbox_dispatcher",
                    "status": status,
                    "detail": detail,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            ),
        )
    except Exception:
        pass


async def dispatch_outbox_once(
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    base_backoff_seconds: float = DEFAULT_BASE_BACKOFF_SECONDS,
    batch_size: int = 10,
) -> dict[str, Any]:
    """
    US-15 / FR-09 / NFR-03 / NFR-04:
    Dispatch PENDING / due RETRYING outbox rows to Mock LOS with:
    - Kill-Switch & Dark Shadow halt check
    - Redis Concurrency Meter (<80% utilization soft cap; >=20% reserved for human staff)
    - Composite Idempotency-Key & scoped capability token headers
    - Exponential backoff on HTTP 409 lock conflicts, transitioning to DLQ after max_attempts
    """
    db = SessionLocal()
    try:
        if _system_flag_enabled(db, "kill_switch_enabled"):
            return {"halted": True, "reason": "kill_switch_enabled", "dispatched": 0, "retrying": 0, "dlq": 0}
        if _system_flag_enabled(db, "dark_shadow_mode"):
            return {"halted": True, "reason": "dark_shadow_mode", "dispatched": 0, "retrying": 0, "dlq": 0}
    finally:
        db.close()

    meter = await _refresh_concurrency_from_los()
    if meter["throttled"]:
        return {
            "halted": False,
            "throttled_by_concurrency": True,
            "concurrency_meter": meter,
            "dispatched": 0,
            "retrying": 0,
            "dlq": 0,
        }

    now = datetime.now(timezone.utc)
    dispatched = 0
    retrying = 0
    dlq = 0

    db = SessionLocal()
    try:
        rows = (
            db.query(TransactionalOutbox)
            .filter(
                TransactionalOutbox.status.in_(["PENDING", "RETRYING"]),
                or_(
                    TransactionalOutbox.next_retry_at.is_(None),
                    TransactionalOutbox.next_retry_at <= now,
                ),
            )
            .order_by(TransactionalOutbox.created_at.asc())
            .with_for_update(skip_locked=True)
            .limit(batch_size)
            .all()
        )

        async with httpx.AsyncClient(timeout=10.0) as client:
            for row in rows:
                # Re-check kill-switch between rows
                if _system_flag_enabled(db, "kill_switch_enabled"):
                    break

                token = mint_mcp_capability_token(
                    loan_id=row.loan_id,
                    tools=["los_write_back"],
                    sub="outbox-dispatcher",
                )
                headers = {
                    "Content-Type": "application/json",
                    "Idempotency-Key": row.idempotency_key,
                    "Authorization": f"Bearer {token}",
                }

                http_status: int | None = None
                succeeded = False
                try:
                    resp = await client.post(
                        f"{settings.mock_los_url}/mock-los/loans/{row.loan_id}/write-back",
                        json={
                            "idempotency_key": row.idempotency_key,
                            "event_type": row.event_type,
                            "payload": row.payload,
                        },
                        headers=headers,
                    )
                    http_status = resp.status_code
                    if "x-concurrency-limit-remaining" in resp.headers:
                        meter = _update_concurrency_meter(int(resp.headers["x-concurrency-limit-remaining"]))
                    succeeded = 200 <= resp.status_code < 300
                except Exception as exc:
                    logger.warning("Outbox HTTP error for %s: %s", row.outbox_id, exc)
                    http_status = 503

                row.attempt_count = (row.attempt_count or 0) + 1
                row.last_http_status = http_status

                if succeeded:
                    row.status = "DISPATCHED"
                    row.next_retry_at = None
                    dispatched += 1
                    _publish_outbox_event(
                        row.loan_id,
                        "DISPATCHED",
                        {"outbox_id": str(row.outbox_id), "idempotency_key": row.idempotency_key, "http_status": http_status},
                    )
                else:
                    if row.attempt_count >= max_attempts:
                        row.status = "DLQ"
                        row.next_retry_at = None
                        dlq += 1
                        _publish_outbox_event(
                            row.loan_id,
                            "DLQ",
                            {
                                "outbox_id": str(row.outbox_id),
                                "idempotency_key": row.idempotency_key,
                                "attempt_count": row.attempt_count,
                                "last_http_status": http_status,
                            },
                        )
                    else:
                        backoff = base_backoff_seconds * (2 ** (row.attempt_count - 1))
                        row.status = "RETRYING"
                        row.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=backoff)
                        retrying += 1
                        _publish_outbox_event(
                            row.loan_id,
                            "RETRYING",
                            {
                                "outbox_id": str(row.outbox_id),
                                "attempt_count": row.attempt_count,
                                "last_http_status": http_status,
                                "backoff_seconds": backoff,
                            },
                        )

                if meter["throttled"]:
                    break

        db.commit()
    finally:
        db.close()

    return {
        "halted": False,
        "throttled_by_concurrency": meter["throttled"],
        "concurrency_meter": meter,
        "dispatched": dispatched,
        "retrying": retrying,
        "dlq": dlq,
    }


async def outbox_background_loop(stop_event: asyncio.Event, poll_interval: float = 2.0) -> None:
    """Background polling loop started inside FastAPI lifespan."""
    while not stop_event.is_set():
        try:
            await dispatch_outbox_once()
        except Exception as exc:
            logger.warning("Outbox background cycle error: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=poll_interval)
        except asyncio.TimeoutError:
            continue
