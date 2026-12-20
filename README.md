# SupportOps

A multi-tenant AI customer-support platform (portfolio demo). Businesses upload documents and connect order data. Their customers chat with an AI that answers with citations, looks up their real orders, and takes simple actions (tickets, refund requests that wait for human approval, escalation).

- Product brief: [`docs/00-product-brief.md`](docs/00-product-brief.md)
- Architecture: [`docs/01-architecture.md`](docs/01-architecture.md)
- Roadmap: [`docs/02-roadmap.md`](docs/02-roadmap.md)
- Decisions (ADRs): [`docs/adr/`](docs/adr/README.md)

**Status:** M0a (scaffold + CI). The API serves `GET /health`; the SPA shows API and database status.

## Repository layout

```
backend/
  src/supportops/   # FastAPI app (package: supportops)
  migrations/       # Alembic (async, psycopg 3)
  tests/            # unit/ and integration/ (integration needs Postgres)
  alembic.ini
frontend/           # Vite + React + TypeScript + Tailwind + shadcn/ui
eval/               # evaluation harness (from M3)
scripts/            # bash helper scripts
docs/               # brief, architecture, roadmap, ADRs, plans
pyproject.toml      # Python project + ruff/mypy/pytest config (uv)
uv.lock             # pinned Python dependencies
```

## Prerequisites

- [uv](https://docs.astral.sh/uv/) 0.11+. It installs Python 3.13 for you; you don't need your own Python.
- Node.js 22+ and npm
- Git Bash (on Windows). Every command below is bash.
- Optional for now: a free [Neon](https://neon.tech) Postgres project with a `dev` branch and a `test` branch.

## Setup

Run from the repo root in Git Bash:

```bash
# 1. The virtual environment lives at ./venv (not uv's default .venv).
#    Add this line to ~/.bashrc so every uv command picks it up:
export UV_PROJECT_ENVIRONMENT=venv

# 2. Install Python 3.13 and the locked backend dependencies (creates ./venv)
uv sync

# 3. Frontend dependencies
(cd frontend && npm install)

# 4. Local config. Fill in the Neon URLs if you have them; blank is fine for now.
cp .env.example .env
```

No need to activate the venv. Call its interpreter directly: `venv/Scripts/python` on Windows, `venv/bin/python` on Linux/macOS.

## Run

Use two terminals.

```bash
# API on http://localhost:8000. --loop is required: see "Windows notes".
# --no-proxy-headers: the app reads X-Forwarded-For itself, and only from trusted proxies.
venv/Scripts/python -m uvicorn supportops.main:app --reload --reload-dir backend/src \
  --loop supportops.eventloop:selector_loop --no-proxy-headers

# SPA on http://localhost:5173
cd frontend && npm run dev
```

Check the API with `curl localhost:8000/health`. It returns `{"status":"ok","db":"ok"}`. The `db` field is `"not_configured"` while `DATABASE_URL` is blank, and `"error"` if the database can't be reached within ~5 s.

## Test and lint

```bash
bash scripts/check.sh          # everything CI runs: ruff, mypy, pytest, eslint, tsc, vitest, build
```

Individual commands:

```bash
venv/Scripts/python -m pytest                    # backend tests
venv/Scripts/python -m pytest -m "not integration"   # unit tests only
venv/Scripts/python -m ruff check .              # lint   (add --fix to autofix)
venv/Scripts/python -m ruff format .             # format
venv/Scripts/python -m mypy                      # types (strict)
cd frontend && npm run lint && npm run typecheck && npm test
```

**Integration tests** (`backend/tests/integration/`) need a real Postgres. They run when `TEST_DATABASE_URL` is set. Point it at the Neon **`test`** branch, never `dev`, because the tests migrate down and up. Without it they are skipped. CI always runs them, against a `pgvector/pgvector:pg17` service container.

## Database migrations

```bash
venv/Scripts/python -m alembic -c backend/alembic.ini upgrade head
venv/Scripts/python -m alembic -c backend/alembic.ini revision -m "add tenants"   # new empty revision
```

The URL comes from `DATABASE_URL`, never from `alembic.ini`.

## Dependencies

- Python: `uv add <pkg>` (runtime), `uv add --dev <pkg>`, `uv add --group eval <pkg>`. Never `pip install`. Commit `pyproject.toml` and `uv.lock` together.
- Before adding a Python package, check it has cp313 wheels for `win_amd64`, `linux/amd64` and `linux/arm64`. The check is in CLAUDE.md; this command does it per platform:
  ```bash
  uv export --no-hashes --no-emit-project --all-groups -q > /tmp/req.txt
  uv pip compile /tmp/req.txt --only-binary :all: --python-version 3.13 \
    --python-platform aarch64-unknown-linux-gnu -q -o /tmp/out.txt && echo OK
  ```
- Frontend: `cd frontend && npm install <pkg>`. TypeScript is pinned to `~6.0` because `typescript-eslint` does not support the TypeScript 7 native compiler yet.

## Windows notes

- **Selector event loop.** psycopg's async mode does not work on Windows' default `ProactorEventLoop`. uvicorn picks Proactor on Windows unless `--reload` is on, so always pass `--loop supportops.eventloop:selector_loop`. Alembic's `env.py` and the pytest config already use the Selector loop.
- `--reload-dir backend/src` keeps the file watcher off `venv/` and `node_modules/`.
- Line endings are LF everywhere (`.gitattributes`).

## CI

`.github/workflows/ci.yml` runs on every push to `main` and on every pull request. Backend: `uv sync --locked`, ruff, mypy, pytest with Postgres. Frontend: `npm ci`, eslint, tsc, vitest, build. Image: builds the `linux/amd64` Docker image and smoke-tests it: a 2 GiB gating run plus report-only 512 MiB runs (see "Deploy").

## Deploy

The API runs on Render's free plan as a Docker image (ADR-0023). Render never builds: it runs the exact image CI tested.

1. **Every PR and push:** the `image` job in `ci.yml` builds the `linux/amd64` image (deps from `uv.lock`, models baked in, non-root user) and runs `scripts/smoke_container.sh` three times:
   - **Gate:** under `--memory 2g` with the reranker on. It must pass with no OOM kill, or the job fails. 2g is a stand-in until the Oracle feature sets the VM's real limit.
   - **Report-only:** twice under `--memory 512m` (Render's free plan), first with the reranker on, then off. These runs never fail the job. They record their memory numbers, or `OOM-killed`, in the job summary. ADR-0023's trigger fired here: the full stack does not fit 512 MiB, so an Oracle Always Free deploy is planned before M2.

   The memory rows and image size appear in the job summary.
2. **Push to `main`:** the image is pushed to GHCR as `ghcr.io/<owner>/supportops:<sha>`. When every job is green, the `deploy` job retags it as `:latest` and calls the Render deploy hook (secret `RENDER_DEPLOY_HOOK_URL`) with that SHA tag.
3. **Render** runs the service from `render.yaml` (Blueprint). Secrets and flags (`DATABASE_URL`, `SPIKE_ENABLED`, `RERANKER_ENABLED`) are set in the Render dashboard, never in the repo.

One-time setup after the first `main` run: in GitHub → Packages, set the `supportops` package to **public** (GHCR packages start private and Render pulls without credentials). Then create the service from the Blueprint, set the env vars, and save its deploy hook URL as the `RENDER_DEPLOY_HOOK_URL` Actions secret.

Scripts (Git Bash, from the repo root):

```bash
bash scripts/check_wheels.sh                       # cp313 wheels resolve for Windows, linux/amd64, linux/arm64
bash scripts/download_models.sh                    # fastembed models into .models/ (MODELS_DIR); skips ones present
bash scripts/measure_rss.sh <base-url> [label] [--header]   # one Markdown row of /spike memory, PASS/FAIL vs 460.8 MiB
bash scripts/measure_cold_start.sh <base-url>      # seconds until /health answers (run after 16+ idle minutes on Render)
```

`measure_rss.sh` needs the memory spike on (`SPIKE_ENABLED=true`): locally, start the API with `SPIKE_ENABLED=true` and no `--reload`. On Windows the memory fields print `n/a` (no `/proc`); real numbers come from CI and Render.
