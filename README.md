# SupportOps

A multi-tenant AI customer-support platform (portfolio demo). Businesses upload documents and connect order data. Their customers chat with an AI that answers with citations, looks up their real orders, and takes simple actions (tickets, refund requests that wait for human approval, escalation).

- Product brief: [`docs/00-product-brief.md`](docs/00-product-brief.md)
- Architecture: [`docs/01-architecture.md`](docs/01-architecture.md)
- Roadmap: [`docs/02-roadmap.md`](docs/02-roadmap.md)
- Decisions (ADRs): [`docs/adr/`](docs/adr/README.md)

**Status:** M3 (RAG chat). Enter the Veloura Outfitters demo with one click, as a customer with a private copy of the sample orders or as an admin who sees the store's indexed policy documents. Customers can ask policy questions in a chat that streams answers with citations to the store's documents, or says it couldn't find the answer and offers a person. The upload admin can sign in with a password and upload Markdown or PDF files. Nothing is hosted yet: the app runs locally and in CI until the Oracle deploy.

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

# 4. Local config. Blank database URLs are fine: the API starts, but login gives 503.
cp .env.example .env
```

### Database setup

There are two roles, so that row-level security (RLS) protects the running API:

| Setting | Role | Used by |
|---|---|---|
| `DATABASE_URL` | Owner (Neon's default role) | Migrations and the seeder |
| `APP_DATABASE_URL` | `supportops_app`, which can't bypass RLS | The API. It never falls back to `DATABASE_URL` |

On the Neon `dev` branch, and again on `test`:

1. In Neon's SQL editor, create the app role. Use SQL, not the Console's "Add role": Console roles can bypass RLS, and the migration refuses to run with one.
   ```sql
   CREATE ROLE supportops_app LOGIN PASSWORD '<long random password>'
     NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
   ```
2. In `.env`, set the direct (not pooled) URLs: `DATABASE_URL` and `APP_DATABASE_URL` for `dev`, `TEST_DATABASE_URL` and `TEST_APP_DATABASE_URL` for `test`.

Then set `JWT_SECRET`, `IP_HASH_SECRET` and `SEED_ADMIN_PASSWORD` in `.env` (`.env.example` shows how to generate them), and fill `dev`:

```bash
venv/Scripts/python -m alembic -c backend/alembic.ini upgrade head   # tables, policies, grants
venv/Scripts/python -m supportops.seed                               # sample tenants, users, orders, documents
bash scripts/download_models.sh                                      # bge-small into .models/ (once)
venv/Scripts/python -m supportops.jobs --drain                       # index the queued documents, then exit
```

You can run the seeder again at any time. It moves the sample dates to today and leaves demo customers alone. It queues only seed documents that are new, changed or failed; `--drain` indexes them.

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

In development the API doesn't run the ingestion worker (`WORKER_IN_PROCESS` is false), so an upload stays `queued` until you index it: run `venv/Scripts/python -m supportops.jobs --drain` (process what is queued, then exit), or `venv/Scripts/python -m supportops.jobs` to keep polling until Ctrl+C. Outside development the worker runs inside the API and an upload wakes it.

Open <http://localhost:5173>. The Vite dev server forwards API paths to port 8000, so the browser sees a single origin, as it will in production (ADR-0024).

The chat needs `GROQ_API_KEY` (and, for the fallback, `GOOGLE_API_KEY`) in `.env`; without a Groq key `POST /chat/...` answers 503. Open the chat from the orders page (`/app/chat`).

Check the API with `curl localhost:8000/health`. It returns `{"status":"ok","db":"ok"}`. The `db` field is `"not_configured"` while `APP_DATABASE_URL` is blank, and `"error"` if the database can't be reached within ~5 s.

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

**Eval** (`eval/README.md`):

```bash
# Eval. The deterministic suite (no LLM, runs in CI) RESETS THE TEST DATABASE: never run it
# at the same time as pytest. Needs the TEST_ URLs and the models (download_models.sh).
venv/Scripts/python -m eval.run --suite deterministic
# The LLM suite: real provider calls, local only (refuses when CI is set). Uses the dev
# database, so it shares the demo's daily model pools; seed and drain first.
venv/Scripts/python -m eval.run --suite llm --ids ret-001,ret-002,una-001

# Live check of every configured answer model (local only, never in CI): one tiny call each.
venv/Scripts/python scripts/smoke_llm_chain.py
```

**Integration tests** (`backend/tests/integration/`) need a real Postgres. They run when `TEST_DATABASE_URL` and `TEST_APP_DATABASE_URL` are set. Point both at the Neon **`test`** branch, never `dev`, because the tests migrate down and up and empty the tables. Without them they are skipped. CI always runs them, against a `pgvector/pgvector:pg17` service container, plus a few that need a superuser. CI also counts rows that crossed a tenant boundary and fails unless the count is 0.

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

`.github/workflows/ci.yml` runs on every push to `main` and on every pull request. Backend: `uv sync --locked`, ruff, mypy, pytest with Postgres, and the cross-tenant leak count. Frontend: `npm ci`, eslint, tsc, vitest, build. Image: builds the `linux/amd64` Docker image and smoke-tests it: a 2 GiB gating run plus report-only 512 MiB runs (see "Deploy").

## Deploy

**Nothing is hosted yet.** No Render service was ever created (the deploy hook secret was never set), and the Oracle deploy follows M2 (ADR-0023, revised 2026-12-21). The steps below describe the Render pipeline as built; the CI `deploy` job skips the Render hook with a warning. The plan was for the API to run on Render's free plan as a Docker image, never built by Render: it runs the exact image CI tested.

1. **Every PR and push:** the `image` job in `ci.yml` builds the `linux/amd64` image (deps from `uv.lock`, models baked in, non-root user) and runs `scripts/smoke_container.sh` three times:
   - **Gate:** under `--memory 2g` with the reranker on. It must pass with no OOM kill, or the job fails. 2g is a stand-in until the Oracle feature sets the VM's real limit.
   - **Report-only:** twice under `--memory 512m` (Render's free plan), first with the reranker on, then off. These runs never fail the job. They record their memory numbers, or `OOM-killed`, in the job summary. ADR-0023's trigger fired here: the full stack does not fit 512 MiB, so an Oracle Always Free deploy is planned, now after M2.

   The memory rows and image size appear in the job summary.
2. **Push to `main`:** the image is pushed to GHCR as `ghcr.io/<owner>/supportops:<sha>`. When every job is green, the `deploy` job retags it as `:latest` and calls the Render deploy hook (secret `RENDER_DEPLOY_HOOK_URL`) with that SHA tag.
3. **Render** runs the service from `render.yaml` (Blueprint). Secrets and flags (`JWT_SECRET`, `IP_HASH_SECRET`, `SPIKE_ENABLED`, `RERANKER_ENABLED`) are set in the Render dashboard, never in the repo. Set the two secrets **before** deploying: outside development the API refuses to start without them. The image sets `APP_ENV=production`, so a host that forgets `APP_ENV` still gets Secure cookies and the secret checks. Local runs get `development` from `.env`, and `scripts/smoke_container.sh` passes `APP_ENV=development` explicitly. Render has no database URL for now, so `/health` says `not_configured` and login gives 503.

One-time setup after the first `main` run: in GitHub → Packages, set the `supportops` package to **public** (GHCR packages start private and Render pulls without credentials). Then create the service from the Blueprint, set the env vars, and save its deploy hook URL as the `RENDER_DEPLOY_HOOK_URL` Actions secret.

Scripts (Git Bash, from the repo root):

```bash
bash scripts/check_wheels.sh                       # cp313 wheels resolve for Windows, linux/amd64, linux/arm64
bash scripts/download_models.sh                    # fastembed models into .models/ (MODELS_DIR); skips ones present
bash scripts/measure_rss.sh <base-url> [label] [--header]   # one Markdown row of /spike memory, PASS/FAIL vs 460.8 MiB
bash scripts/measure_cold_start.sh <base-url>      # seconds until /health answers (run after 16+ idle minutes on Render)
```

`measure_rss.sh` needs the memory spike on (`SPIKE_ENABLED=true`): locally, start the API with `SPIKE_ENABLED=true` and no `--reload`. On Windows the memory fields print `n/a` (no `/proc`); real numbers come from CI and Render.

## Production database setup

Done once, as part of the Oracle deploy. Until then the `prod` branch stays empty.

1. **Create the app role** on the `prod` branch, in Neon's SQL editor, with its own password. It must exist before the migration, which checks that it can't bypass RLS.
   ```sql
   CREATE ROLE supportops_app LOGIN PASSWORD '<long random password>'
     NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
   ```
2. **Migrate and seed** from your machine. Real environment variables override `.env`, so this shell, and only this one, points at `prod`. `read -rs` keeps the values off the screen and out of the shell history.
   ```bash
   export APP_ENV=production CORS_ORIGINS='[]'
   read -rs -p "Owner URL of prod: " DATABASE_URL && export DATABASE_URL
   read -rs -p "Upload admin password (20+ characters): " SEED_ADMIN_PASSWORD && export SEED_ADMIN_PASSWORD

   venv/Scripts/python -m alembic -c backend/alembic.ini upgrade head
   venv/Scripts/python -m supportops.seed
   ```
   The seed documents are only queued here: the worker inside the API indexes them once it starts.
   Both commands load the same settings as the API. With `APP_ENV=production` they therefore also need `JWT_SECRET` and `IP_HASH_SECRET` (at least 32 bytes each), from `.env` or the environment, although they don't use them.
3. **Configure the host:** `APP_ENV=production` (already the image's default), `APP_DATABASE_URL` (the `supportops_app` URL), and new values for `JWT_SECRET` and `IP_HASH_SECRET`. Never give the host `DATABASE_URL`. Set `TRUSTED_PROXY_COUNT` to the number of proxies in front of the API, or every visitor shares one demo limit.
4. **Check:** `/health` says `"db":"ok"`, and "Try as customer" shows the sample orders. Close the shell from step 2.
