Development Docker Workflow
===========================

Quick summary
- Uses bind mounts (`:delegated`) so source code edits appear inside containers immediately without rebuilding.
- `backend`, `mcp-rules`, and `mock-los` run `uvicorn` with `--reload` and `--reload-dir /app`.
- `frontend` runs the Vite dev server on `:5173`; `node_modules` is preserved via an anonymous volume.
- `mcp-rules` is strictly isolated with zero LLM API keys in its environment.

First-time setup
1. Copy `.env.example` to `.env` and add your `LLM_API_KEY`:

```bash
cp .env.example .env
```

2. Build and start all 6 services:

```bash
docker compose up --build
```

Daily commands
- Fast restart (no image rebuild):

```bash
docker compose up -d
docker compose logs -f
```

- Rebuild after changing `requirements.txt` or `package.json`:

```bash
docker compose build backend mcp-rules mock-los frontend
docker compose up -d
```

- Verify service health (`US-01` verification):

```bash
curl -sf http://localhost:8000/healthz
curl -sf http://localhost:8000/readyz
curl -sf http://localhost:8001/healthz
curl -sf http://localhost:8002/healthz
```

Service URLs
- Citation Console UI: `http://localhost:5173`
- Backend API: `http://localhost:8000` (Swagger docs: `/docs`)
- Isolated MCP Rules Server: `http://localhost:8001`
- Mock LOS Simulator: `http://localhost:8002`
- PostgreSQL 16: `localhost:5432` (`postgres` / `password` / `preuw_db`)
- Redis 7: `localhost:6379`

macOS note
- If Vite misses file-change events on macOS, uncomment `CHOKIDAR_USEPOLLING=true` in `docker-compose.override.yml` under `frontend`.
