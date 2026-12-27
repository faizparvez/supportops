# Architecture Decision Records

Each significant technical decision is recorded here using [`0000-template.md`](0000-template.md). A decision is changed by writing a new ADR that supersedes the old one, never by rewriting history.

| # | Decision | Status |
|---|---|---|
| [0001](0001-python-3.13-and-uv.md) | Python 3.13 managed with uv | Accepted |
| [0002](0002-fastapi-backend.md) | FastAPI for the backend API | Accepted |
| [0003](0003-frontend-vite-react-spa.md) | Vite + React + TypeScript SPA | Accepted |
| [0004](0004-neon-postgres-pgvector.md) | Neon Postgres + pgvector as the single datastore | Accepted (revised: upload bytes kept until a final state) |
| [0005](0005-own-hybrid-retrieval-sql.md) | Own retrieval tables with hybrid SQL search (RRF) | Accepted |
| [0006](0006-postgres-skip-locked-job-queue.md) | Postgres job table with a SKIP LOCKED worker | Accepted (revised: heartbeat deferred) |
| [0007](0007-llm-providers-groq-gemini.md) | Groq primary, Gemini Flash-Lite fallback | Accepted |
| [0008](0008-llm-abstraction-langchain-interface.md) | LangChain chat-model interface as provider abstraction | Accepted |
| [0009](0009-embeddings-fastembed-bge-small.md) | Local CPU embeddings: fastembed + bge-small-en-v1.5 | Accepted (English-only confirmed) |
| [0010](0010-reranker-minilm.md) | Cross-encoder reranking with MiniLM-L6 | Accepted |
| [0011](0011-orchestration-langgraph.md) | LangGraph StateGraph + Postgres checkpointer | Accepted |
| [0012](0012-auth-own-jwt.md) | Own auth: argon2 + JWT cookie | Accepted (revised: ephemeral demo customers; cookie section superseded by 0024; demo-admin scope claim) |
| [0013](0013-multi-tenancy-shared-schema-rls.md) | Shared schema + tenant_id + row-level security | Accepted |
| [0014](0014-streaming-sse.md) | Server-Sent Events for chat streaming | Accepted |
| [0015](0015-guardrails-prompt-injection.md) | Layered prompt-injection defence | Accepted (Groq-hosted Prompt Guard 2 confirmed) |
| [0016](0016-guardrails-pii-presidio.md) | PII masking with Presidio | Accepted |
| [0017](0017-guardrails-output-checks.md) | Deterministic output checks | Accepted |
| [0018](0018-rate-limiting-postgres.md) | Postgres rate limits + token-based daily LLM budget | Accepted |
| [0019](0019-observability-langfuse.md) | Langfuse Cloud traces; own tables for dashboard | Accepted (Langfuse confirmed) |
| [0020](0020-evaluation-harness-ragas.md) | Own eval harness + Ragas | Accepted |
| [0021](0021-testing-pytest-ruff-mypy.md) | pytest, ruff, mypy; Vitest | Accepted |
| [0022](0022-ci-github-actions.md) | GitHub Actions CI with pgvector service container | Accepted (public repo confirmed) |
| [0023](0023-deployment-render-oracle.md) | Render free primary, Oracle Always Free fallback | Host decision superseded by 0025 (health contract and image rules still apply) |
| [0024](0024-same-origin-spa-lax-cookie.md) | Same-origin SPA, `SameSite=Lax` cookie, session-bound CSRF token | Accepted (supersedes 0012's cookie section) |
| [0025](0025-azure-vm-host.md) | Azure VM host, deployed by SHA over a forced-command SSH key | Accepted (supersedes 0023's host decision) |
| [0026](0026-graph-runtime-and-checkpointer.md) | Graph runtime: separate checkpoint pool, owner-role setup, `context` not state, own tool executor, per-turn call cap | Accepted (refines 0011) |
| [0027](0027-refund-uniqueness-decision-first-resume-and-lock.md) | Refund uniqueness index, decision committed before the resume, session advisory lock, idempotent resume | Accepted (refines 0011 and 0026) |

"Default" means the ADR rests on an open question the author hasn't answered yet. It is revisited if the answer differs.

**Revision 2026-11-28 (verification review):** ADRs 0001, 0006, 0007, 0009, 0010, 0011, 0013, 0015, 0016, 0018 and 0023 were corrected. Each carries a `Revised` line saying what changed. Only one default changed: 0015's injection detector, which moved from local ONNX to the Groq API.

**Revision 2026-11-28 (plan 02, architecture and roadmap):** the author confirmed the four open defaults (0009 English-only, 0015 Groq-hosted Prompt Guard 2, 0019 Langfuse, 0022 public repo). 0012 now creates an ephemeral demo customer per one-click login, and the demo admin cannot upload. 0023 builds an `amd64`-only image in CI or on Render (no local Docker), with `arm64` added only if we move to Oracle, and the memory spike loads the real dependency set.

**Revision 2026-12-20 (M1, auth and tenant isolation):** 0024 supersedes 0012's cookie section and changes the cross-origin and Cloudflare Pages lines in 0003 and 0023. 0013 now handles a missing or empty tenant setting, and 0018 counts the demo cap on `users`.

**Revision 2026-12-21 (M2, document ingestion):** 0004 keeps upload bytes in Postgres only until a document is indexed or failed. 0006 defers the lease heartbeat. 0023 records that no Render service was ever created and that the Oracle migration now follows M2; its host decision is unchanged.

**Revision 2026-12-25 (spec 05, Azure VM deploy):** 0025 supersedes 0023's host decision: an `amd64` Azure VM running Compose and Caddy, deployed by SHA over a forced-command SSH key with a health-gated rollback. 0023 gains a status line and is otherwise unchanged. 0022 drops the planned `arm64` build.

**Revision 2026-12-27 (spec 06, M4 and M5):** 0026 records the graph runtime and 0027 the refund rules around it. 0012 gains an optional `demo_customer_id` claim for the demo admin's scope.
