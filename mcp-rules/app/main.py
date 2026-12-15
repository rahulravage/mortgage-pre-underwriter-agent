import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(
    title="Isolated Deterministic MCP Rules Server",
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
    # Guardrail GR-01 / GR-06: verify zero LLM API keys exist in this isolated container
    llm_key_present = any(
        os.environ.get(k) for k in ("LLM_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY")
    )
    return {
        "status": "ok",
        "service": "mcp-rules",
        "version": "0.1.0-mvp",
        "zero_llm_isolation_verified": not llm_key_present,
    }
