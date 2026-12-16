import asyncio
import hashlib
import hmac
import json
import uuid

from fastapi.testclient import TestClient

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


def _cleanup_loan(loan_id: str) -> None:
    db = SessionLocal()
    try:
        row = db.get(Loan, loan_id)
        if row:
            db.delete(row)
            db.commit()
    finally:
        db.close()


def test_dark_shadow_mode_blocks_all_outbox_writes():
    loan_id = f"TEST-SHADOW-{uuid.uuid4().hex[:8]}"
    db = SessionLocal()
    try:
        db.add(
            Loan(
                loan_id=loan_id,
                borrower_pair_id="BP-01",
                mismo_payload={"borrower_full_name": "Shadow Test Borrower"},
                los_state_hash=f"hash-{loan_id}",
                doc_bundle_sha256="bundle-shadow-1",
                complexity_tier=1,
                status="DOSSIER_READY",
            )
        )
        db.commit()
    finally:
        db.close()

    try:
        r_on = client.post(
            "/api/system/shadow-mode",
            json={"enabled": True, "actor_id": "cro_admin", "reason": "90-day shadow validation"},
        )
        assert r_on.status_code == 200
        assert r_on.json()["enabled"] is True

        # Committing under Dark Shadow Mode produces SHADOW_COMMITTED and 0 outbox rows
        r_commit = client.post(f"/api/loans/{loan_id}/commit", json={"actor_id": "uw_shadow"})
        assert r_commit.status_code == 200
        assert r_commit.json()["status"] == "SHADOW_COMMITTED"
        assert r_commit.json()["dark_shadow"] is True
        assert r_commit.json()["outbox_id"] is None

        db = SessionLocal()
        try:
            assert db.query(TransactionalOutbox).filter(TransactionalOutbox.loan_id == loan_id).count() == 0
        finally:
            db.close()

        # Dispatcher also halts cleanly with 0 outbound calls
        disp = asyncio.run(dispatch_outbox_once())
        assert disp["halted"] is True
        assert disp["reason"] == "dark_shadow_mode"
    finally:
        client.post("/api/system/shadow-mode", json={"enabled": False, "actor_id": "test_cleanup"})
        _cleanup_loan(loan_id)


def test_kill_switch_diverts_webhooks_and_halts_outbox():
    loan_id = f"TEST-KILL-{uuid.uuid4().hex[:8]}"
    event_id = f"evt-kill-{uuid.uuid4().hex[:8]}"
    payload = {
        "event_type": "loan.created",
        "loan_id": loan_id,
        "borrower_pair_id": "BP-01",
        "mismo_payload": {"borrower_full_name": "Kill Switch Test"},
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")

    try:
        r_on = client.post(
            "/api/system/kill-switch",
            json={"enabled": True, "actor_id": "ops_admin", "reason": "Emergency halt drill"},
        )
        assert r_on.status_code == 200
        assert r_on.json()["enabled"] is True

        # Verify status endpoint reflects kill-switch live
        r_status = client.get("/api/system/status")
        assert r_status.status_code == 200
        assert r_status.json()["kill_switch_enabled"]["enabled"] is True

        # Incoming webhook immediately diverts to human queue
        r_wh = client.post(
            "/webhooks/los",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Event-ID": event_id,
                "X-Signature-SHA256": _sign(raw),
            },
        )
        assert r_wh.status_code == 202
        assert r_wh.json()["processed_status"] == "ROUTED_HUMAN_QUEUE"

        db = SessionLocal()
        try:
            loan = db.get(Loan, loan_id)
            assert loan is not None
            assert loan.status == "ROUTED_HUMAN_QUEUE"
        finally:
            db.close()

        # Outbox dispatcher halts immediately
        disp = asyncio.run(dispatch_outbox_once())
        assert disp["halted"] is True
        assert disp["reason"] == "kill_switch_enabled"
    finally:
        client.post("/api/system/kill-switch", json={"enabled": False, "actor_id": "test_cleanup"})
        _cleanup_loan(loan_id)
