# SupportOps

A multi-tenant AI customer-support platform (portfolio demo). Businesses upload documents and connect order data. Their customers chat with an AI that answers with citations, looks up their real orders, and takes simple actions (tickets, refund requests that wait for human approval, escalation).

- Product brief: [`docs/00-product-brief.md`](docs/00-product-brief.md)
- Architecture: [`docs/01-architecture.md`](docs/01-architecture.md)
- Roadmap: [`docs/02-roadmap.md`](docs/02-roadmap.md)
- Decisions (ADRs): [`docs/adr/`](docs/adr/README.md)

**Status:** M5. A LangGraph conversation graph routes each message by intent: policy questions get cited answers from the store's documents, order questions use order-lookup tools, and complaints can open a ticket or escalate to a person. Refund requests are checked against the policy in code, then **paused until an admin approves or rejects them**; the AI can never move money (refunds are mocked). Enter the Veloura Outfitters demo with one click, as a customer with a private copy of the sample orders or as an admin who sees the indexed documents and the approvals queue. Production runs on one Azure VM, deployed from `main` by CI (see "Deploy").

**Live demo:** <https://supportops.me/app/>

## Architecture

Simplified from [`docs/01-architecture.md`](docs/01-architecture.md): only what exists as of M5. Guardrails and Langfuse tracing come in M6 and M7.

```mermaid
flowchart LR
    SPA[React SPA<br/>served by FastAPI, one origin]
    subgraph API["FastAPI container (Azure VM, behind Caddy)"]
        R[API routers<br/>auth, demo, orders, documents,<br/>chat SSE, approvals]
        AUTH[Auth dependency<br/>JWT cookie to Principal]
        GR[Graph runner<br/>ownership guard,<br/>sole checkpointer user]
        RET[Retrieval<br/>hybrid search + reranker]
        LLM[LLM chain<br/>budgeted models with fallback]
        W[Job worker<br/>document ingestion]
        EMB[fastembed<br/>bge-small + MiniLM-L6]
    end
    subgraph Neon["Neon Postgres + pgvector"]
        APP[(app tables + RLS)]
        VEC[(chunks: vectors + full text)]
        CK[(LangGraph checkpoints<br/>outside RLS)]
        JOBS[(jobs, rate_counters, llm_calls)]
    end
    GROQ[Groq<br/>3 answer models]
    GEM[Gemini Flash-Lite<br/>fallback]

    SPA -- "HTTPS + SSE" --> R
    R --> AUTH
    R --> GR
    R --> APP
    GR --> RET --> VEC
    RET --> EMB
    GR --> LLM --> GROQ
    LLM --> GEM
    GR --> CK
    W --> JOBS
    W --> EMB
    W --> VEC
```

## Results

Measured by the eval harness (`eval/README.md`) and the test suite.

| Measure | Result |
|---|---|
| Retrieval recall@5 (29 golden questions) | 0.966 |
| Retrieval MRR (29 golden questions, reranker on) | 0.925 |
| Action scenarios (tools, refunds, approvals) | 24 of 24, score 1.0. A scripted model stands in for the LLM; the graph, refund policy and database are real |
| Cross-tenant leaks | 0 in 261 probes |
| Tests passing | 1807 |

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

# SPA on http://localhost:5173/app/
cd frontend && npm run dev
```

In development the API doesn't run the ingestion worker (`WORKER_IN_PROCESS` is false), so an upload stays `queued` until you index it: run `venv/Scripts/python -m supportops.jobs --drain` (process what is queued, then exit), or `venv/Scripts/python -m supportops.jobs` to keep polling until Ctrl+C. Outside development the worker runs inside the API and an upload wakes it.

Open <http://localhost:5173/app/> (`/` redirects there: the SPA lives under `/app`, as in production). The Vite dev server forwards API paths to port 8000, so the browser sees a single origin, as it will in production (ADR-0024).

The chat needs `GROQ_API_KEY` (and, for the fallback, `GOOGLE_API_KEY`) in `.env`; without a Groq key `POST /chat/...` answers 503. Open the chat from the orders page (`/app/chat`).

**Refund approvals.** Ask the chat for a refund (for example "refund VO-10023, wrong size"). If the policy allows it, the chat shows "Awaiting review" and its input is disabled. Press "Review as admin" to open the admin page, which lists only your own pending refunds; give a reason and approve or reject. "Back to my chat" returns to your customer session. The chat polls the saved messages (every 4 s, every 15 s after 3 minutes, and at once when the tab regains focus) and shows the outcome when it arrives. A reload reopens your newest open conversation. If a decision was saved but the customer wasn't told (the row shows Retry), Retry repeats the saved decision.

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
# The structured-output check (classifier and refund-details prompts, one real call each on the
# smallest Groq model). Local only: it refuses when CI is set and exits 2 without GROQ_API_KEY.
venv/Scripts/python scripts/smoke_llm_chain.py --structured
```

**Integration tests** (`backend/tests/integration/`) need a real Postgres. They run when `TEST_DATABASE_URL` and `TEST_APP_DATABASE_URL` are set. Point both at the Neon **`test`** branch, never `dev`, because the tests migrate down and up and empty the tables. Without them they are skipped. CI always runs them, against a `pgvector/pgvector:pg17` service container, plus a few that need a superuser. CI also counts rows that crossed a tenant boundary and fails unless the count is 0.

## Database migrations

```bash
venv/Scripts/python -m alembic -c backend/alembic.ini upgrade head
venv/Scripts/python -m alembic -c backend/alembic.ini revision -m "add tenants"   # new empty revision
```

LangGraph's checkpoint tables are created by its own setup, not by Alembic. Run it after every `upgrade head` (it is safe to repeat), and again after upgrading `langgraph-checkpoint-postgres`:

```bash
venv/Scripts/python -m supportops.graph.setup    # owner role (DATABASE_URL): creates the tables, grants the app role
```

The URL comes from `DATABASE_URL`, never from `alembic.ini`. Production (`prod`) is migrated from the laptop **before** the feature that needs it is merged: see the runbook's [Migrations before merge](docs/runbook-azure-vm.md#migrations-before-merge).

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

Production is one Azure VM (Ubuntu 24.04, `amd64`) running Docker Compose: the `app` container (the exact image CI tested, addressed by commit SHA) and Caddy (automatic HTTPS for the domain). FastAPI serves the built SPA under `/app` from the same origin (ADR-0024). The decision is [ADR-0025](docs/adr/0025-azure-vm-host.md); building, operating and repairing the VM is in the [runbook](docs/runbook-azure-vm.md).

1. **Every PR and push:** the `image` job in `ci.yml` builds the `linux/amd64` image (deps from `uv.lock`, models baked in, the SPA built in a separate Node stage, non-root user), checks the VM's `deploy/compose.yaml` (`scripts/check_compose.sh`), and runs `scripts/smoke_container.sh` three times:
   - **Gate:** under `--memory 2g` with the reranker on. It must pass with no OOM kill, or the job fails. 2g is the VM's real container limit (`mem_limit` and `memswap_limit` in `deploy/compose.yaml`).
   - **Report-only:** twice under `--memory 512m`, first with the reranker on, then off. These runs never fail the job. They record their memory numbers, or `OOM-killed`, in the job summary, against the 512 MiB Render free limit that ADR-0023 measured (the full stack doesn't fit it, which is why the host is a VM).

   The memory rows and image size appear in the job summary.
2. **Push to `main`:** the image is pushed to GHCR as `ghcr.io/<owner>/supportops:<sha>` (the package is public, so the VM pulls with no credential). When every job is green, the `deploy` job sends that SHA over SSH to a key whose forced command is `deploy/deploy.sh`. The script checks the secrets file, pulls, restarts `app`, waits for `/health` with `"db":"ok"` inside the container, confirms the image, and rolls back to the previous SHA if anything fails. The job then checks `https://<domain>/health` from outside. Without the five deploy settings (runbook, step 9) the job warns and skips.
3. **On the VM:** secrets live only in `/etc/supportops/app.env` (mode `600`, single-quoted values, never `DATABASE_URL`). The image sets `APP_ENV=production`, so a host that forgets `APP_ENV` still gets Secure cookies and the secret checks. Local runs get `development` from `.env`, and `scripts/smoke_container.sh` passes `APP_ENV=development` explicitly.

The Compose file, Caddyfile and deploy script are copied to the VM by hand when they change (runbook, step 6); CI only ever sends a SHA. Rollback is one command on the VM (runbook, "Manual rollback").

Scripts (Git Bash, from the repo root):

```bash
bash scripts/check_wheels.sh                       # cp313 wheels resolve for Windows, linux/amd64, linux/arm64
bash scripts/download_models.sh                    # fastembed models into .models/ (MODELS_DIR); skips ones present
bash scripts/measure_rss.sh <base-url> [label] [--header]   # one Markdown row of /spike memory, PASS/FAIL vs 460.8 MiB
bash scripts/measure_cold_start.sh <base-url>      # seconds until /health answers (after the host has been idle)
bash scripts/check_spa_base.sh frontend/dist       # every built asset URL starts with /app/
bash scripts/check_compose.sh <image>              # CI: deploy/compose.yaml limits, ports, env_file (needs Docker)
```

`measure_rss.sh` needs the memory spike on (`SPIKE_ENABLED=true`): locally, start the API with `SPIKE_ENABLED=true` and no `--reload`. On Windows the memory fields print `n/a` (no `/proc`); real numbers come from CI. On the VM, memory is measured from the container's cgroup instead (runbook, "Measurements").

## Production database setup

Moved to the runbook: [Production database setup](docs/runbook-azure-vm.md#production-database-setup) (the `supportops_app` role, migrating and seeding `prod` from the laptop with the owner URL entered by `read -rs`, and the checks).
