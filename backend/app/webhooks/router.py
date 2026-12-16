from datetime import datetime, timezone
import hashlib
import hmac
import json
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request, status
import redis
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import Loan, LoanDocument, SystemConfig, WebhookEvent
from app.db.session import get_db
from app.graph.workflow import run_workflow_for_loan_background
from app.ocr.extractor import run_ocr_for_loan_background

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

DEDUP_TTL_SECONDS = 86400


def _compute_hmac(raw_body: bytes, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def _canonical_hash(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _is_kill_switch_enabled(db: Session) -> bool:
    row = db.get(SystemConfig, "kill_switch_enabled")
    if not row or not isinstance(row.config_value, dict):
        return False
    return bool(row.config_value.get("enabled", False))


def _recompute_doc_bundle_hash(db: Session, loan_id: str) -> str:
    docs = (
        db.query(LoanDocument)
        .filter(LoanDocument.loan_id == loan_id)
        .order_by(LoanDocument.filename.asc(), LoanDocument.sha256.asc())
        .all()
    )
    joined = "|".join(f"{d.filename}:{d.sha256}" for d in docs)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


@router.post("/los", status_code=status.HTTP_202_ACCEPTED)
async def ingest_los_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_signature_sha256: str | None = Header(default=None, alias="X-Signature-SHA256"),
    x_event_id: str | None = Header(default=None, alias="X-Event-ID"),
    db: Session = Depends(get_db),
) -> dict:
    raw_body = await request.body()
    event_id = x_event_id or f"evt-{uuid.uuid4()}"

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}") from exc

    event_type = str(payload.get("event_type", "unknown"))
    loan_id = payload.get("loan_id")

    expected_sig = _compute_hmac(raw_body, settings.webhook_hmac_secret)
    provided_sig = (x_signature_sha256 or "").removeprefix("sha256=").strip()
    sig_valid = bool(provided_sig) and hmac.compare_digest(provided_sig, expected_sig)

    if not sig_valid:
        if not db.get(WebhookEvent, event_id):
            db.add(
                WebhookEvent(
                    event_id=event_id,
                    loan_id=loan_id,
                    event_type=event_type,
                    signature_valid=False,
                    payload=payload,
                    processed_status="REJECTED_INVALID_SIGNATURE",
                )
            )
            db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid X-Signature-SHA256")

    # Redis deduplication check (0 duplicate processing)
    r = redis.from_url(settings.redis_url, decode_responses=True)
    dedup_key = f"webhook:dedup:{event_id}"
    is_new = r.set(dedup_key, "1", nx=True, ex=DEDUP_TTL_SECONDS)
    if not is_new or db.get(WebhookEvent, event_id) is not None:
        return {
            "accepted": True,
            "event_id": event_id,
            "loan_id": loan_id,
            "event_type": event_type,
            "duplicate": True,
        }

    kill_switch = _is_kill_switch_enabled(db)
    processed_status = "ROUTED_HUMAN_QUEUE" if kill_switch else "ACCEPTED"

    db.add(
        WebhookEvent(
            event_id=event_id,
            loan_id=loan_id,
            event_type=event_type,
            signature_valid=True,
            payload=payload,
            processed_status=processed_status,
        )
    )

    los_state_hash = None
    doc_bundle_sha256 = None

    if loan_id:
        loan = db.get(Loan, loan_id)
        mismo = payload.get("mismo_payload") or {}
        borrower_pair_id = str(payload.get("borrower_pair_id") or mismo.get("borrower_pair_id") or "BP-01")

        if event_type in ("loan.created", "loan.field_changed"):
            los_state_hash = _canonical_hash(mismo)
            if loan is None:
                loan = Loan(
                    loan_id=loan_id,
                    borrower_pair_id=borrower_pair_id,
                    mismo_payload=mismo,
                    los_state_hash=los_state_hash,
                    status="ROUTED_HUMAN_QUEUE" if kill_switch else "INGESTED",
                )
                db.add(loan)
            else:
                loan.mismo_payload = mismo
                loan.los_state_hash = los_state_hash
                loan.status = "ROUTED_HUMAN_QUEUE" if kill_switch else "UPDATED"
        elif loan is None:
            los_state_hash = _canonical_hash({"loan_id": loan_id})
            loan = Loan(
                loan_id=loan_id,
                borrower_pair_id=borrower_pair_id,
                mismo_payload=mismo,
                los_state_hash=los_state_hash,
                status="ROUTED_HUMAN_QUEUE" if kill_switch else "INGESTED",
            )
            db.add(loan)
            db.flush()
        else:
            los_state_hash = loan.los_state_hash
            if kill_switch:
                loan.status = "ROUTED_HUMAN_QUEUE"

        if event_type == "document.uploaded":
            documents = payload.get("documents") or []
            if "document" in payload and isinstance(payload["document"], dict):
                documents = [payload["document"]]
            for doc in documents:
                existing_doc = (
                    db.query(LoanDocument)
                    .filter(
                        LoanDocument.loan_id == loan_id,
                        LoanDocument.filename == str(doc["filename"]),
                        LoanDocument.sha256 == str(doc["sha256"]),
                    )
                    .first()
                )
                if existing_doc is None:
                    db.add(
                        LoanDocument(
                            doc_id=uuid.uuid4(),
                            loan_id=loan_id,
                            borrower_pair_id=str(doc.get("borrower_pair_id", borrower_pair_id)),
                            doc_type=str(doc.get("doc_type", "UNKNOWN")),
                            filename=str(doc["filename"]),
                            sha256=str(doc["sha256"]),
                            page_count=int(doc.get("page_count", 1)),
                            storage_uri=str(doc["storage_uri"]),
                            ocr_status="PENDING",
                        )
                    )
            db.flush()
            doc_bundle_sha256 = _recompute_doc_bundle_hash(db, loan_id)
            loan.doc_bundle_sha256 = doc_bundle_sha256

    db.commit()

    if loan_id and event_type == "document.uploaded" and not kill_switch:
        background_tasks.add_task(run_ocr_for_loan_background, loan_id)
        background_tasks.add_task(run_workflow_for_loan_background, loan_id)

    # Publish lightweight SSE notification for live UI trace
    if loan_id:
        r.publish(
            f"loan_events:{loan_id}",
            json.dumps(
                {
                    "event_type": event_type,
                    "event_id": event_id,
                    "loan_id": loan_id,
                    "status": processed_status,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            ),
        )

    return {
        "accepted": True,
        "event_id": event_id,
        "loan_id": loan_id,
        "event_type": event_type,
        "duplicate": False,
        "processed_status": processed_status,
        "los_state_hash": los_state_hash,
        "doc_bundle_sha256": doc_bundle_sha256,
    }


@router.get("/events")
def list_webhook_events(limit: int = 25, db: Session = Depends(get_db)) -> dict:
    rows = (
        db.query(WebhookEvent)
        .order_by(WebhookEvent.received_at.desc())
        .limit(min(limit, 100))
        .all()
    )
    return {
        "count": len(rows),
        "events": [
            {
                "event_id": e.event_id,
                "loan_id": e.loan_id,
                "event_type": e.event_type,
                "signature_valid": e.signature_valid,
                "processed_status": e.processed_status,
                "received_at": e.received_at.isoformat() if e.received_at else None,
            }
            for e in rows
        ],
    }
