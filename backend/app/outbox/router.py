from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db.models import TransactionalOutbox
from app.db.session import get_db
from app.outbox.dispatcher import dispatch_outbox_once, get_concurrency_meter_status

router = APIRouter(prefix="/api/outbox", tags=["outbox"])


@router.get("")
def list_outbox_events(limit: int = 50, db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = (
        db.query(TransactionalOutbox)
        .order_by(TransactionalOutbox.created_at.desc())
        .limit(min(limit, 200))
        .all()
    )
    return {
        "count": len(rows),
        "concurrency_meter": get_concurrency_meter_status(),
        "events": [
            {
                "outbox_id": str(r.outbox_id),
                "idempotency_key": r.idempotency_key,
                "loan_id": r.loan_id,
                "event_type": r.event_type,
                "status": r.status,
                "attempt_count": r.attempt_count,
                "last_http_status": r.last_http_status,
                "next_retry_at": r.next_retry_at.isoformat() if r.next_retry_at else None,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
    }


@router.post("/dispatch")
async def trigger_outbox_dispatch() -> dict[str, Any]:
    return await dispatch_outbox_once()
