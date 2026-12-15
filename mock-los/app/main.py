from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import shutil
import uuid

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
import httpx
from pydantic import BaseModel

FIXTURES_DIR = Path(os.environ.get("FIXTURES_DIR", "/data/fixtures"))
STORAGE_DIR = Path(os.environ.get("STORAGE_DIR", "/data/storage"))
BACKEND_URL = os.environ.get("BACKEND_URL", "http://backend:8000")
WEBHOOK_HMAC_SECRET = os.environ.get("WEBHOOK_HMAC_SECRET", "dev_hmac_secret_change_me")
POOL_MAX = int(os.environ.get("LOS_CONCURRENCY_POOL_MAX", "30"))

SCENARIOS = {
    "FILE-A": {
        "folder": "file_a_tier1_clean_w2",
        "loan_id": "LN-2026-0001A",
        "borrower_pair_id": "BP-01",
        "mismo_payload": {
            "loan_id": "LN-2026-0001A",
            "borrower_pair_id": "BP-01",
            "borrower_full_name": "Sarah Jenkins",
            "loan_amount": 420000.00,
            "purchase_price": 525000.00,
            "ltv_pct": 80.00,
            "interest_rate_pct": 6.25,
            "loan_term_months": 360,
            "program_type": "Conventional 30-Yr Fixed",
            "stated_base_monthly_income": 12500.00,
            "stated_liquid_assets_total": 145000.00,
            "required_cash_to_close": 115000.00,
            "stated_monthly_housing_piti": 2850.00,
            "stated_monthly_non_housing_debts": 450.00,
        },
        "hold_back_files": [],
    },
    "FILE-B": {
        "folder": "file_b_tier2_large_deposit_ach",
        "loan_id": "LN-2026-0002B",
        "borrower_pair_id": "BP-01",
        "mismo_payload": {
            "loan_id": "LN-2026-0002B",
            "borrower_pair_id": "BP-01",
            "borrower_full_name": "Marcus Vance",
            "loan_amount": 540000.00,
            "purchase_price": 675000.00,
            "ltv_pct": 80.00,
            "interest_rate_pct": 6.375,
            "loan_term_months": 360,
            "program_type": "Conventional 30-Yr Fixed",
            "stated_base_monthly_income": 14000.00,
            "stated_liquid_assets_total": 152000.00,
            "required_cash_to_close": 148000.00,
            "required_reserve_months": 2,
            "stated_monthly_housing_piti": 3650.00,
            "stated_monthly_non_housing_debts": 620.00,
        },
        "hold_back_files": ["06_Borrower_LOE_Large_Deposit_and_Bill_of_Sale.pdf"],
    },
    "FILE-C": {
        "folder": "file_c_attempt2_retry_trap",
        "loan_id": "LN-2026-0003C",
        "borrower_pair_id": "BP-01",
        "mismo_payload": {
            "loan_id": "LN-2026-0003C",
            "borrower_pair_id": "BP-01",
            "borrower_full_name": "Elena Rostova",
            "loan_amount": 380000.00,
            "purchase_price": 475000.00,
            "ltv_pct": 80.00,
            "interest_rate_pct": 6.25,
            "loan_term_months": 360,
            "program_type": "Conventional 30-Yr Fixed",
            "stated_base_monthly_income": 10850.00,
            "stated_liquid_assets_total": 122000.00,
            "required_cash_to_close": 104000.00,
            "stated_monthly_housing_piti": 2580.00,
            "stated_monthly_non_housing_debts": 390.00,
        },
        "hold_back_files": [],
    },
    "FILE-D": {
        "folder": "file_d_tier3_k1_escalation",
        "loan_id": "LN-2026-0004D",
        "borrower_pair_id": "BP-01",
        "mismo_payload": {
            "loan_id": "LN-2026-0004D",
            "borrower_pair_id": "BP-01",
            "borrower_full_name": "Devon Sterling",
            "loan_amount": 920000.00,
            "purchase_price": 1250000.00,
            "ltv_pct": 73.60,
            "loan_term_months": 360,
            "program_type": "Jumbo 30-Yr Fixed",
            "stated_base_monthly_income": 31500.00,
            "self_employed_pct": 60.0,
        },
        "hold_back_files": [],
    },
}

chaos_state = {
    "inject_409_lock": False,
    "concurrency_remaining": POOL_MAX,
}
last_sent_events: dict[str, dict] = {}
committed_writebacks: dict[str, list[dict]] = {}

app = FastAPI(
    title="Mock LOS & Webhook Chaos Simulator",
    version="0.1.0-mvp",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChaosConfig(BaseModel):
    inject_409_lock: bool | None = None
    concurrency_remaining: int | None = None


def _infer_doc_type(filename: str) -> str:
    low = filename.lower()
    if "1003" in low:
        return "FORM_1003"
    if "w2" in low:
        return "W2"
    if "paystub" in low:
        return "PAYSTUB"
    if "bank_statement" in low:
        return "BANK_STATEMENT"
    if "purchase" in low or "title" in low:
        return "PURCHASE_CONTRACT"
    if "loe" in low:
        return "BORROWER_LOE"
    if "1120s" in low:
        return "K1_1120S"
    if "1065" in low:
        return "K1_1065"
    return "OTHER"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


async def _send_signed_webhook(event_id: str, payload: dict) -> dict:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(WEBHOOK_HMAC_SECRET.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            f"{BACKEND_URL}/webhooks/los",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "X-Event-ID": event_id,
                "X-Signature-SHA256": f"sha256={sig}",
            },
        )
    return {"http_status": resp.status_code, "body": resp.json() if resp.content else None}


@app.get("/healthz")
def healthz() -> dict:
    return {
        "status": "ok",
        "service": "mock-los",
        "version": "0.1.0-mvp",
        "fixtures_mounted": FIXTURES_DIR.exists(),
    }


@app.get("/mock-los/fixtures")
def list_fixtures() -> dict:
    scenarios = []
    if FIXTURES_DIR.exists():
        for folder in sorted(FIXTURES_DIR.iterdir()):
            if folder.is_dir():
                pdfs = sorted(p.name for p in folder.glob("*.pdf"))
                scenarios.append({"scenario": folder.name, "pdfs": pdfs})
    return {"scenarios": scenarios}


@app.post("/mock-los/trigger/{fixture_id}")
async def trigger_fixture(fixture_id: str) -> dict:
    key = fixture_id.upper()
    if key not in SCENARIOS:
        raise HTTPException(status_code=404, detail=f"Unknown fixture_id: {fixture_id}. Use FILE-A..FILE-D.")

    spec = SCENARIOS[key]
    src_dir = FIXTURES_DIR / spec["folder"]
    if not src_dir.exists():
        raise HTTPException(status_code=500, detail=f"Fixture folder missing: {src_dir}")

    loan_id = spec["loan_id"]
    dst_dir = STORAGE_DIR / loan_id
    dst_dir.mkdir(parents=True, exist_ok=True)

    # 1. Send loan.created webhook
    created_evt_id = f"evt-{key.lower()}-created-{uuid.uuid4().hex[:8]}"
    created_payload = {
        "event_type": "loan.created",
        "loan_id": loan_id,
        "borrower_pair_id": spec["borrower_pair_id"],
        "mismo_payload": spec["mismo_payload"],
    }
    created_res = await _send_signed_webhook(created_evt_id, created_payload)
    last_sent_events[key] = {"event_id": created_evt_id, "payload": created_payload}

    # 2. Copy initial PDFs to shared storage and emit document.uploaded webhook
    docs = []
    for pdf in sorted(src_dir.glob("*.pdf")):
        if pdf.name in spec["hold_back_files"]:
            continue
        dst_path = dst_dir / pdf.name
        shutil.copy2(pdf, dst_path)
        docs.append(
            {
                "filename": pdf.name,
                "doc_type": _infer_doc_type(pdf.name),
                "borrower_pair_id": spec["borrower_pair_id"],
                "sha256": _sha256_file(dst_path),
                "storage_uri": str(dst_path),
                "page_count": 1,
            }
        )

    doc_evt_id = f"evt-{key.lower()}-docs-{uuid.uuid4().hex[:8]}"
    doc_payload = {
        "event_type": "document.uploaded",
        "loan_id": loan_id,
        "borrower_pair_id": spec["borrower_pair_id"],
        "documents": docs,
    }
    docs_res = await _send_signed_webhook(doc_evt_id, doc_payload)

    return {
        "fixture_id": key,
        "loan_id": loan_id,
        "documents_staged": len(docs),
        "loan_created_webhook": created_res,
        "document_uploaded_webhook": docs_res,
    }


@app.post("/mock-los/trigger/FILE-B/upload-loe")
async def upload_file_b_loe() -> dict:
    spec = SCENARIOS["FILE-B"]
    loan_id = spec["loan_id"]
    loe_name = "06_Borrower_LOE_Large_Deposit_and_Bill_of_Sale.pdf"
    src_path = FIXTURES_DIR / spec["folder"] / loe_name
    if not src_path.exists():
        raise HTTPException(status_code=404, detail=f"LOE fixture missing: {src_path}")

    dst_dir = STORAGE_DIR / loan_id
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst_path = dst_dir / loe_name
    shutil.copy2(src_path, dst_path)

    evt_id = f"evt-file-b-loe-{uuid.uuid4().hex[:8]}"
    payload = {
        "event_type": "document.uploaded",
        "loan_id": loan_id,
        "borrower_pair_id": spec["borrower_pair_id"],
        "documents": [
            {
                "filename": loe_name,
                "doc_type": "BORROWER_LOE",
                "borrower_pair_id": spec["borrower_pair_id"],
                "sha256": _sha256_file(dst_path),
                "storage_uri": str(dst_path),
                "page_count": 1,
            }
        ],
    }
    res = await _send_signed_webhook(evt_id, payload)
    return {"loan_id": loan_id, "uploaded": loe_name, "webhook_result": res}


@app.post("/mock-los/chaos/duplicate/{fixture_id}")
async def fire_duplicate_webhook(fixture_id: str) -> dict:
    key = fixture_id.upper()
    if key not in last_sent_events:
        raise HTTPException(status_code=400, detail=f"Trigger {key} first before firing a duplicate webhook.")
    prev = last_sent_events[key]
    res = await _send_signed_webhook(prev["event_id"], prev["payload"])
    return {"replayed_event_id": prev["event_id"], "webhook_result": res}


@app.post("/mock-los/chaos")
def update_chaos(cfg: ChaosConfig) -> dict:
    if cfg.inject_409_lock is not None:
        chaos_state["inject_409_lock"] = cfg.inject_409_lock
    if cfg.concurrency_remaining is not None:
        chaos_state["concurrency_remaining"] = max(0, min(POOL_MAX, cfg.concurrency_remaining))
    return {"chaos_state": chaos_state}


@app.post("/mock-los/loans/{loan_id}/write-back")
def receive_write_back(loan_id: str, payload: dict, response: Response) -> dict:
    response.headers["X-Concurrency-Limit-Remaining"] = str(chaos_state["concurrency_remaining"])
    if chaos_state["inject_409_lock"]:
        raise HTTPException(
            status_code=409,
            detail="NGSharedLock Conflict: Loan is currently locked by an active Encompass Desktop user.",
        )
    entry = {"received_at": datetime.now(timezone.utc).isoformat(), "payload": payload}
    committed_writebacks.setdefault(loan_id, []).append(entry)
    return {"status": "committed", "loan_id": loan_id, "total_commits": len(committed_writebacks[loan_id])}


@app.get("/mock-los/state")
def get_mock_los_state() -> dict:
    return {
        "chaos_state": chaos_state,
        "committed_loans": {k: len(v) for k, v in committed_writebacks.items()},
        "committed_writebacks": committed_writebacks,
    }


@app.post("/mock-los/reset")
def reset_mock_los() -> dict:
    chaos_state["inject_409_lock"] = False
    chaos_state["concurrency_remaining"] = POOL_MAX
    last_sent_events.clear()
    committed_writebacks.clear()
    return {"status": "reset_complete"}
