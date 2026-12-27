# CLAUDE.md

Guidance for Claude Code when working in this repository.

## Project

SupportOps: a multi-tenant AI customer-support platform (portfolio demo). Businesses upload documents and connect orders/tickets data; their customers chat with an AI that answers with citations, looks up real account data, and takes simple actions (create ticket, request refund, escalate). Demo tenant: "Veloura Outfitters" (clothing/sneaker store, ~30 sample orders). A tiny second tenant (a project-management app) exists only to prove cross-tenant isolation.

The full product brief is `docs/00-product-brief.md`. Read it before making design decisions. Do not contradict it without asking. Other planning docs live in `docs/` (ADRs in `docs/adr/`, numbered plans in `docs/plans/`, starting with `docs/plans/01-tech-stack-and-architecture-decisions.md`).

The design and build order live in four docs. Read the relevant one before starting a milestone:
- `docs/01-architecture.md`: components, data model, conversation graph, isolation strategy, request flows.
- `docs/02-roadmap.md`: milestones M0a–M9 as vertical slices, with acceptance criteria and required tests.
- `docs/03-eval-plan.md`: datasets, metrics, CI gates, publishing.
- `docs/04-resume-map.md`: concept → milestone → file. Update its paths when a milestone lands.

## Current state

M0a, M0b, M1, M2 (slim), M3, M4 and M5 done. M1: `tenants`, `users`, `orders` and `order_items` with forced RLS, JWT cookie sessions with CSRF, one-click demo login, seeder, demo-user cleanup, SPA login and orders pages. M2: `documents`, `chunks` and `jobs` with forced RLS, Markdown and PDF upload, a `SKIP LOCKED` ingestion worker (`supportops.jobs`) with leases and fenced completion, bge-small embeddings, seeded policy documents, and the admin document list. M3: `conversations`, `messages`, `llm_calls` (forced RLS) and `rate_counters`; hybrid search (pgvector + full-text, RRF) with a MiniLM rerank; a three-Groq-model chain with a Gemini fallback, each model behind a daily token and request pool; a grounded prompt with a citation check in code and abstention with a human offer; `POST /conversations` and an SSE `POST /chat/{id}/messages`; per-IP chat and login limits; the SPA chat page; the golden set with a deterministic eval in CI and a local LLM eval. M4: a LangGraph conversation graph (intent routing, order lookup tools, tickets, escalation) with Postgres checkpoints behind an ownership guard. M5: refunds with a policy check in code, a human approval that pauses the graph, a decision-first resume under a per-conversation lock, a demo-admin scope, the approvals queue, chat polling, and an action eval in CI. Feature 05 (Azure deploy) is also done and live at https://supportops.me. See Commands below. The stack is recorded in `docs/adr/` (index: `docs/adr/README.md`). Summary:

- **Backend:** Python 3.13 + uv, FastAPI, SQLAlchemy 2 async + Alembic, psycopg 3.
- **Frontend:** Vite + React + TypeScript SPA.
- **Data:** Neon Postgres + pgvector for everything, including LangGraph checkpoints, the job queue and rate limits. Tenant isolation via `tenant_id` + RLS.
- **AI:** LangGraph `StateGraph` with `AsyncPostgresSaver`. LangChain chat-model interface with Groq primary and Gemini Flash-Lite fallback. fastembed with bge-small-en-v1.5 for embeddings and MiniLM-L6 for reranking.
- **Safety, monitoring, quality:** Presidio, Prompt Guard 2 (Groq-hosted), Langfuse Cloud, own eval harness + Ragas.
- **Isolation rule:** LangGraph checkpoint tables are outside RLS, so every path that reads or resumes graph state must go through the ownership guard (ADR-0011).
- **Deploy:** Azure VM (Docker Compose + Caddy), GHCR image by SHA, CI deploys over SSH (ADR-0025); Render and Oracle are not used.

## Environment (hard constraints)

- Dev machine: Windows 11, Intel i5-1235U, 16 GB RAM, NO dedicated GPU, ~290 GB free disk.
- The user types in PowerShell; YOU run commands in Git Bash. Write all commands, scripts and docs bash-compatible. No PowerShell-only syntax in scripts.
- Windows pitfalls: forward slashes in paths, LF line endings (`.gitattributes` enforces this), avoid symlinks, avoid heavy background services and file watchers.
- Everything must be FREE to build and run (free tiers, open source, local CPU models).
- No GPU: embeddings and rerankers must be small CPU models. LLMs come from free API tiers behind a provider abstraction (swappable, never hardcoded to one vendor).
- Keep RAM low: no more than ~2 heavy local services at once. Prefer hosted free-tier Postgres over Docker Desktop unless an ADR says otherwise.
- The project uses **Python 3.13** (ADR-0001) as the conservative choice. 3.14 is viable (Presidio, onnxruntime, spaCy and fastembed now support it) but has less mileage across the whole dependency set. The system's Python 3.14.10 is not used for this project. Before adding any dependency, check it has cp313 wheels for `win_amd64`, `linux/amd64` and `linux/arm64` (Oracle fallback host). If not, say so.
- psycopg async needs a Selector event loop on Windows, not the default Proactor loop.

## Python

- Dependencies are managed with **uv**: `pyproject.toml` declares them, and `uv.lock` pins them (commit both). Add packages with `uv add <pkg>`, never `pip install`.
- The virtual environment is `venv/` at the repo root (gitignored), created by uv with `UV_PROJECT_ENVIRONMENT=venv`. Never install packages globally.
- `UV_PROJECT_ENVIRONMENT=venv` must be set for every `uv` command (export it in the same command; shell state does not persist), or uv creates a stray `.venv/`.
- Never activate it (shell state does not persist between your commands). Call it directly in Git Bash style: `venv/Scripts/python -m pytest`, `venv/Scripts/python -m <tool>`.

## Architectural requirements (from the brief)

- **Tenant isolation is a hard invariant.** Each company's documents and data are fully separate; customers see only their own company's and their own data. Verified by an automated test.
- **Roles:** admin (uploads docs, approves/rejects risky actions, monitors) and customer (chats).
- **Grounded answers.** Answers come from the tenant's documents with citations, streamed to the client. If the documents lack the answer, say so and offer a human. Never invent.
- **Conversation workflow.** A stateful graph (not a single prompt) classifies intent (question, order issue, refund, complaint), routes to the right handler, can pause/resume, and can hand off to a human.
- **Tools:** order lookup, list orders, create ticket, request refund, escalate.
- **Human approval is enforced in code, not only in prompts.** Refunds pause until an admin approves or rejects. The AI can never move money; refunds are mocked. Every step is logged.
- **Ingestion** (PDF, Markdown, web pages) runs as background jobs with statuses: queued, processing, indexed, failed.
- **Safety:** prompt-injection resistance (user messages and uploaded documents), PII masking, output checking, rate limiting.
- **Evaluation:** a fixed test set (retrieval with known sources, action scenarios, attacks) is rerun on every change; publish retrieval quality, faithfulness, tool/approval correctness, and attacks blocked.
- **Admin dashboard:** conversations, tool-call log, approvals queue, cost, response time.

## Working rules

- Plan before coding on any milestone-sized task, and wait for approval.
- Build in small vertical slices: one feature = tests + docs + commit. Branches are created by /create-spec or by the user; Claude never creates them otherwise.
- Write tests first for tenant isolation, approvals, and guardrails.
- Security rules (tenant scoping, approvals) live in code, never only in prompt instructions.
- Never commit secrets. Use `.env` (gitignored) and keep `.env.example` current.
- Record every significant technical decision as an ADR in `docs/adr/` (context, options, decision, tradeoffs).
- After each feature, the user runs /learn. docs/learning/ is gitignored: never commit it or link to it from committed docs.
- The author is a student who must explain every part in interviews: prefer clear, idiomatic code over clever abstractions, and briefly explain non-obvious choices.

## Out of scope

Real payments/refunds, voice, enterprise features (SSO, billing, compliance), fine-tuning, high-concurrency scale. The public demo has one-click login, strict usage limits, and no visitor uploads.

## Commands

All commands run from the repo root in Git Bash. Full explanations are in `README.md`.

```bash
# Install
export UV_PROJECT_ENVIRONMENT=venv && uv sync          # Python 3.13 + locked deps into venv/
(cd frontend && npm install)

# Run (two processes). --loop is required on Windows (psycopg async needs a Selector loop).
# --no-proxy-headers: the app itself decides which X-Forwarded-For entry to trust (R32).
venv/Scripts/python -m uvicorn supportops.main:app --reload --reload-dir backend/src --loop supportops.eventloop:selector_loop --no-proxy-headers
(cd frontend && npm run dev)                            # http://localhost:5173

# Everything CI runs
bash scripts/check.sh

# Backend
venv/Scripts/python -m pytest                           # unit + integration (integration skips without TEST_DATABASE_URL)
venv/Scripts/python -m pytest -m "not integration"      # unit only
venv/Scripts/python -m pytest backend/tests/unit/test_health.py::test_health_returns_ok   # single test
venv/Scripts/python -m ruff check . && venv/Scripts/python -m ruff format --check .
venv/Scripts/python -m mypy

# Frontend (in frontend/)
npm run lint && npm run typecheck && npm test && npm run build

# Migrations
venv/Scripts/python -m alembic -c backend/alembic.ini upgrade head
venv/Scripts/python -m alembic -c backend/alembic.ini revision -m "<message>"

# Seed the dev database (safe to rerun). Migrations and the seeder use DATABASE_URL (owner role);
# the API uses only APP_DATABASE_URL (supportops_app, which RLS applies to).
venv/Scripts/python -m supportops.seed

# Models for the worker and the real-model test (once; skips what is present).
bash scripts/download_models.sh

# Ingestion worker, app role only (APP_DATABASE_URL). Off inside the API in development.
venv/Scripts/python -m supportops.jobs --drain     # index everything queued, then exit
venv/Scripts/python -m supportops.jobs             # poll until Ctrl+C

# Eval. The deterministic suite (no LLM, runs in CI) RESETS THE TEST DATABASE: never run it
# at the same time as pytest. Needs the TEST_ URLs and the models (download_models.sh).
venv/Scripts/python -m eval.run --suite deterministic
# The LLM suite: real provider calls, local only (refuses when CI is set). Uses the dev
# database, so it shares the demo's daily model pools; seed and drain first.
venv/Scripts/python -m eval.run --suite llm --ids ret-001,ret-002,una-001
# Measure the primary model that serves chat (spends its pool; warns with today's usage first).
# --repeat N reports each question's citation-check failure share.
venv/Scripts/python -m eval.run --suite llm --model openai/gpt-oss-120b --allow-primary --repeat 5 --ids ret-001

# Live check of every configured answer model (local only, never in CI): one tiny call each.
venv/Scripts/python scripts/smoke_llm_chain.py
# The structured-output check (classifier and refund-details prompts, one real call each on the
# smallest Groq model). Local only: it refuses when CI is set and exits 2 without GROQ_API_KEY.
venv/Scripts/python scripts/smoke_llm_chain.py --structured
```

- Tests read `TEST_DATABASE_URL` and `TEST_APP_DATABASE_URL` (Neon `test` branch), never the dev URLs: `backend/tests/conftest.py` swaps them in, because integration tests migrate down and up.
- Background servers: start them with the Bash tool's `run_in_background`, not `( cmd & )` subshells, and stop them with PowerShell `Stop-Process`.

<!-- learning-kit:start -->
## Learning workflow

- The learner is described in `docs/learning/PROFILE.md`; kit settings are in `.claude/learning.conf`. Notes are written by the `/primer` and `/learn` skills, which run in subagents. Do not write teaching content in the chat yourself unless asked.
- While implementing, whenever you make a non-obvious choice, append ONE line to `docs/learning/.decisions-log.md`: `<branch> | <decision> | <why> | <alternative rejected>`. Do not explain it at length in chat. `/learn` turns these lines into the note.
- Every implementation plan lists the new concepts it introduces and ends with the task "run /learn". A hook blocks `git push` from a feature branch that changes code without a learning note.
- Give public functions a short docstring that says WHY they exist.
<!-- learning-kit:end -->

<!-- sdd-kit:start -->
## Feature workflow (spec-driven)

Every feature follows: `/create-spec` → review the spec → `/design` → review the design → `/tasks` → `/build` → `/validate` → `/test-feature` → `/code-review-feature` → (`/learn`) → `/ship-feature`. Run `/feature-status` to see where a feature is.

- Feature documents live in `docs/specs/NN-slug/`: `spec.md`, `design.md`, `tasks.md`, `validation.md`, `test-report.md`, `review.md`. They are the source of truth for the feature: build only what they say, and propose changes to them rather than drifting silently.
- Branches are `feat/NN-slug`. Only `/create-spec` (creates and switches to the branch) and `/ship-feature` (push, PR, merge, delete, switch to main) may change branches, because running them is the user's request. Otherwise never create, switch, merge or push branches unless the user asks in their current message.
- Never build on `main`.
- Keep the session small: subagents write reports into the feature folder and reply in a few lines. Never paste spec, design, review or test files into chat; the user reads them in the editor. `/clear` between stages is always safe.
- Critical or high review findings block `/ship-feature` unless the user explicitly overrides.
<!-- sdd-kit:end -->
