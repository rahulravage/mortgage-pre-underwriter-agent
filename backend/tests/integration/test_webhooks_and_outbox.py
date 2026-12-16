import asyncio
import hashlib
import hmac
import json
import uuid

from fastapi.testclient import TestClient
import httpx

from app.config import settings
from app.db.models import Loan, TransactionalOutbox
from app.db.session import SessionLocal
from app.main import app
from app.outbox.dispatcher import dispatch_outbox_once

client = TestClient(app)


def _sign(raw: bytes) -> str:
    return "sha256=" + hmac.new(
        settings.webhook_hmac_secret.encode("utf-8"), raw, hashlib.sha256
    ).hexdigest()


def _seed_outbox_loan(loan_id: str) -> uuid.UUID:
    outbox_id = uuid.uuid4()
    db = SessionLocal()
    try:
        existing = db.get(Loan, loan_id)
        if existing:
            db.delete(existing)
            db.commit()
        db.add(
            Loan(
                loan_id=loan_id,
                borrower_pair_id="BP-01",
                mismo_payload={"borrower_full_name": "Outbox Test Borrower"},
                los_state_hash=f"hash-{loan_id}",
                doc_bundle_sha256=f"bundle-{loan_id}",
                complexity_tier=1,
                status="COMMITTED",
            )
        )
        db.flush()
        db.add(
            TransactionalOutbox(
                outbox_id=outbox_id,
                idempotency_key=f"{loan_id}:bundle-{loan_id}:fnma-2026.1:commit_dossier",
                loan_id=loan_id,
                event_type="dossier.attach_pdf",
                payload={"loan_id": loan_id, "approved_by": "uw_test"},
                status="PENDING",
                attempt_count=0,
            )
        )
        db.commit()
    finally:
        db.close()
    return outbox_id


def _cleanup_loan(loan_id: str) -> None:
    db = SessionLocal()
    try:
        row = db.get(Loan, loan_id)
        if row:
            db.delete(row)
            db.commit()
    finally:
        db.close()


def test_ingress_hmac_verification_and_redis_dedup():
    loan_id = f"TEST-INGRESS-{uuid.uuid4().hex[:8]}"
    event_id = f"evt-ingress-{uuid.uuid4().hex[:8]}"
    payload = {
        "event_type": "loan.created",
        "loan_id": loan_id,
        "borrower_pair_id": "BP-01",
        "mismo_payload": {"borrower_full_name": "Ingress Test"},
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")

    try:
        # 1. Invalid HMAC -> HTTP 401
        r_bad = client.post(
            "/webhooks/los",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Event-ID": f"bad-{event_id}",
                "X-Signature-SHA256": "sha256=deadbeef",
            },
        )
        assert r_bad.status_code == 401

        # 2. Valid HMAC -> HTTP 202, duplicate=False
        sig = _sign(raw)
        r_ok = client.post(
            "/webhooks/los",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Event-ID": event_id,
                "X-Signature-SHA256": sig,
            },
        )
        assert r_ok.status_code == 202
        assert r_ok.json()["duplicate"] is False

        # 3. Duplicate X-Event-ID -> HTTP 202, duplicate=True
        r_dup = client.post(
            "/webhooks/los",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Event-ID": event_id,
                "X-Signature-SHA256": sig,
            },
        )
        assert r_dup.status_code == 202
        assert r_dup.json()["duplicate"] is True
    finally:
        _cleanup_loan(loan_id)


def test_outbox_dispatch_and_concurrency_meter_throttling():
    loan_id = f"TEST-OUTBOX-OK-{uuid.uuid4().hex[:8]}"
    outbox_id = _seed_outbox_loan(loan_id)

    try:
        # Simulate Mock LOS pool at 25/30 active -> only 5 remaining (< 20% reserved floor of 6)
        httpx.post(
            f"{settings.mock_los_url}/mock-los/chaos",
            json={"inject_409_lock": False, "concurrency_remaining": 5},
            timeout=5.0,
        ).raise_for_status()

        res_throttled = asyncio.run(dispatch_outbox_once())
        assert res_throttled["throttled_by_concurrency"] is True
        assert res_throttled["dispatched"] == 0

        # Restore headroom to 30/30 -> dispatch succeeds cleanly
        httpx.post(
            f"{settings.mock_los_url}/mock-los/chaos",
            json={"inject_409_lock": False, "concurrency_remaining": 30},
            timeout=5.0,
        ).raise_for_status()

        res_ok = asyncio.run(dispatch_outbox_once())
        assert res_ok["throttled_by_concurrency"] is False
        assert res_ok["dispatched"] >= 1

        db = SessionLocal()
        try:
            row = db.get(TransactionalOutbox, outbox_id)
            assert row is not None
            assert row.status == "DISPATCHED"
            assert row.last_http_status == 200
            assert row.attempt_count == 1
        finally:
            db.close()
    finally:
        httpx.post(
            f"{settings.mock_los_url}/mock-los/chaos",
            json={"inject_409_lock": False, "concurrency_remaining": 30},
            timeout=5.0,
        )
        _cleanup_loan(loan_id)


def test_outbox_409_lock_exponential_backoff_and_dlq():
    loan_id = f"TEST-OUTBOX-409-{uuid.uuid4().hex[:8]}"
    outbox_id = _seed_outbox_loan(loan_id)

    try:
        # Inject HTTP 409 lock conflict in Mock LOS
        httpx.post(
            f"{settings.mock_los_url}/mock-los/chaos",
            json={"inject_409_lock": True, "concurrency_remaining": 30},
            timeout=5.0,
        ).raise_for_status()

        # Attempt 1 -> RETRYING with HTTP 409
        r1 = asyncio.run(dispatch_outbox_once(max_attempts=3, base_backoff_seconds=0.0))
        assert r1["retrying"] >= 1
        db = SessionLocal()
        try:
            row = db.get(TransactionalOutbox, outbox_id)
            assert row.status == "RETRYING"
            assert row.last_http_status == 409
            assert row.attempt_count == 1
        finally:
            db.close()

        # Attempt 2 -> RETRYING with HTTP 409
        r2 = asyncio.run(dispatch_outbox_once(max_attempts=3, base_backoff_seconds=0.0))
        assert r2["retrying"] >= 1

        # Attempt 3 -> DLQ after exhausting max_attempts=3
        r3 = asyncio.run(dispatch_outbox_once(max_attempts=3, base_backoff_seconds=0.0))
        assert r3["dlq"] >= 1

        db = SessionLocal()
        try:
            row = db.get(TransactionalOutbox, outbox_id)
            assert row.status == "DLQ"
            assert row.last_http_status == 409
            assert row.attempt_count == 3
        finally:
            db.close()
    finally:
        httpx.post(
            f"{settings.mock_los_url}/mock-los/chaos",
            json={"inject_409_lock": False, "concurrency_remaining": 30},
            timeout=5.0,
        )
        _cleanup_loan(loan_id)
