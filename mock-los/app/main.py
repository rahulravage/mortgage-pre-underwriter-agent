import os
from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

FIXTURES_DIR = Path(os.environ.get("FIXTURES_DIR", "/data/fixtures"))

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
