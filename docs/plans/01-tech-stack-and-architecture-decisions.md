# Plan 01: Tech stack and architecture decisions

- **Status:** Approved 2026-11-28. Every decision below is recorded as an ADR in `docs/adr/` (index: `docs/adr/README.md`).
- **Revised:** 2026-11-28 after a verification review. Changes:
  - corrected the Python 3.14 claims
  - Prompt Guard defaults to the Groq API
  - ownership guard on all graph-state paths
  - lease-based job requeue
  - token-based LLM budget
  - unverified Gemini and Render figures marked
  
  See the `Revised` lines in the ADRs.
- **Next:** scaffolding (first milestone), which is planned separately.

## Context

SupportOps is still at the planning stage: the repo holds only `docs/00-product-brief.md` and `CLAUDE.md`. Before scaffolding, we need one stack decision for each layer. Each decision is checked against four hard constraints: free to build and run, CPU-only 16 GB Windows laptop (i5-1235U), hiring signal for AI and agentic engineer roles, and explainable in an interview. I researched current versions, free-tier limits and known issues on the web (Nov 2026). Sources are listed at the end.

**Python version: use 3.13 as the conservative choice.** 3.14 is viable: Presidio 2.2.366 allows `<3.15`, onnxruntime 1.32.0 ships cp314 Windows wheels, and spaCy 3.8.18 and fastembed 0.9.1 support it. However, the full dependency set (LangGraph and LangChain providers, Ragas, spaCy models, `linux/arm64` wheels for the Oracle fallback) has had longer exposure on 3.13. A trial 3.14 lock at scaffold time may justify switching later (ADR-0001).

## 1. Decision table

| Layer | Option A | Option B | Recommendation and why |
|---|---|---|---|
| Language / packaging | Python 3.13 + **uv** (`uv.lock`, venv kept at `venv/` via `UV_PROJECT_ENVIRONMENT=venv`) | Python 3.13 + pip + pip-tools (`requirements.in` → hashed `requirements.txt`) | **A.** uv installs Python 3.13 itself, so no separate installer is needed. It is fast, produces a reproducible lockfile, and is the 2026 norm. The cost is that the `pip` commands in CLAUDE.md change. **Chosen by the author.** |
| Backend / API | **FastAPI** (async, Pydantic v2, SSE) | Django + Ninja | **FastAPI**, which confirms your leaning. Async suits LLM I/O and streaming, and it is what AI-engineer job descriptions list. Django's admin is tempting, but it adds a second way of doing everything. |
| Frontend | **Vite + React + TypeScript SPA** (static hosting) | Next.js App Router on Vercel | **Vite SPA. This challenges your leaning.** The AI backend is what you are being hired for. A SPA uses about half the dev RAM of `next dev`, has no server components or BFF to explain, and talks directly to FastAPI over SSE, so Vercel function limits never apply. It can be hosted free on Cloudflare Pages or Vercel. **Chosen by the author over Next.js.** UI: Tailwind + shadcn/ui; data fetching: TanStack Query. |
| Database + vectors | **Neon Postgres (free) + pgvector** | Supabase free + pgvector | **Neon.** It allows 1 GB per project and 100 CU-hours a month, and it scales to zero without pausing the project. Supabase free gives 500 MB and pauses after a week idle. **One Postgres holds everything:** relational data, vectors, LangGraph checkpoints, the job queue and rate-limit counters. A separate Neon branch serves dev and tests, so there is no Docker Desktop. Driver: **psycopg 3** (cp314/cp313 Windows wheels exist), shared with the LangGraph checkpointer. ORM: SQLAlchemy 2 (async) + Alembic. |
| Retrieval store design | **Own tables + SQL**: `chunks(tenant_id, doc_id, embedding vector(384), tsv tsvector)`; HNSW + full-text search, merged with RRF (rank fusion) | `langchain-postgres` PGVector store | **Own tables.** PGVector's fixed schema doesn't fit row-level security (RLS) or hybrid search. Writing your own hybrid SQL is a strong interview story. A thin wrapper exposes it as a LangChain `BaseRetriever`. |
| Background jobs | **Own Postgres job table**, `SELECT … FOR UPDATE SKIP LOCKED` worker (~150 lines) | Procrastinate (Postgres-backed library) | **Own table.** Job states map one-to-one to the document statuses (queued/processing/indexed/failed). It adds no dependency and is fully explainable. Procrastinate is publicly looking for maintainers, and arq is in maintenance-only mode. In production the worker runs as an asyncio task inside the API process, because Render free has no background workers. **Stuck jobs:** a lease with heartbeats, a reaper that re-queues jobs whose lease expired (with backoff and `max_attempts`), and fenced completion (`WHERE locked_by = me`). **Injection scanning** throttles to the detector's 30 RPM and retries 429s with backoff, so large documents index slowly (~30 windows a minute). |
| LLM providers | **Groq free** (~30 RPM, ~1K RPD; **tokens are the binding limit**: `gpt-oss-120b` 8K TPM / 200K TPD, to be console-verified) as primary, **Gemini Flash-Lite free** (~15 RPM / ~500 RPD, **unverified until checked in AI Studio**) as fallback | OpenRouter `:free` (50 RPD without a $10 top-up) | **Groq primary + Gemini fallback.** At ~3K tokens per LLM call and two calls per turn, 200K TPD is only ~30-35 turns a day per model (an estimate, measured in M3). Avoid Gemini Flash as primary: recent reports show about 20 RPD (also unverified). Cerebras is now a one-time $5 trial, not a free tier. Use separate keys or projects per environment (dev / eval / demo) so they don't share quotas. |
| LLM abstraction | **LangChain chat-model interface** (`init_chat_model` + `.with_fallbacks()`) behind our own `llm.get_model(role)` | LiteLLM | **LangChain interface.** It is already a dependency through LangGraph, plugs straight into tracing and tool calling, and avoids a second abstraction layer. Model IDs live in config by role (`router`, `answer`, `judge`), never in code. |
| Embeddings | **fastembed (ONNX) + `BAAI/bge-small-en-v1.5`** (33M params, 384 dims) | sentence-transformers (pulls in PyTorch, a ~1-2 GB install) | **fastembed.** It needs no PyTorch, runs well on CPU and loads quickly. If retrieval evals come in weak, the alternative is `granite-embedding-small-english-r2` (47M params). |
| Reranker | **fastembed `TextCrossEncoder` with `Xenova/ms-marco-MiniLM-L-6-v2`** (22M params), reranking the top 20 → 5 | `BAAI/bge-reranker-base` (278M params) | **MiniLM-L6.** It is small enough for a laptop and a small server (Render's 512 MB is unconfirmed). It sits behind a flag so production can turn it off if memory runs short. My searches found no published CPU latency figures, so we measure it ourselves in the first milestone. |
| Orchestration | **LangGraph `StateGraph` + `AsyncPostgresSaver`** | LangChain `create_agent` prebuilt | **Explicit LangGraph graph**, which confirms your leaning. The mapping of concepts to places is below. |
| Auth | **Own auth**: argon2 password hashing (pwdlib) + JWT (PyJWT) in an httpOnly cookie, with role and tenant claims | Clerk or Supabase Auth | **Own auth.** It is small, has no vendor lock-in, and the tenant and role claims are ours to explain. One-click demo login means issuing a token for a seeded demo user, with tight limits. |
| Multi-tenancy | **Shared schema + `tenant_id` + Postgres RLS** (`SET LOCAL app.tenant_id` per transaction; non-owner app role; `FORCE ROW LEVEL SECURITY`) | Schema per tenant | **Shared schema + RLS.** This is defence in depth: the repository layer filters by tenant, and the database enforces it again. Tenant and customer IDs come from the JWT and are injected into tools, never taken from the LLM's arguments. |
| Streaming | **SSE** (`sse-starlette`) driven by LangGraph `astream(stream_mode=["messages","updates","custom"])` | WebSockets | **SSE.** Chat is server→client, it works over plain HTTP, and it is simple to explain. The client uses `fetch` + `ReadableStream` (POST body). Events: `token`, `citation`, `tool_call`, `awaiting_approval`, `suggestions`, `done`. |
| Guardrails: injection | **Layered**: structural controls first (retrieved text fenced as untrusted data; documents can never grant tools; tools scoped in code; approval gate), then a classifier **Llama Prompt Guard 2 22M** on user messages and on chunks at ingestion | LLM Guard scanners | **Layered + Prompt Guard 2 22M, default backend = Groq API** (`meta-llama/llama-prompt-guard-2-22m`, revised from local ONNX).
- Pros: no host RAM, and no licence or ONNX work.
- Tradeoffs: a **Preview** model, a network hop per scan, user text and chunks go to a third party (PII masked first), a **512-token** context (text is windowed), and **30 RPM** (chat gets priority, and ingestion throttles).
- Local ONNX remains the switch-over, and the heuristic plus LLM check is the fallback.
- One report says LLM Guard is archived. |
| Guardrails: PII | **Presidio** with the small spaCy model (`en_core_web_sm`) + custom recognizers (order IDs, cards, phones, emails) | Regex only | **Presidio** (2.2.366 supports Python 3.11-3.14). It masks PII before text goes into logs, traces and LLM prompts that don't need it. Configure the small model, because the default large model is ~560 MB. |
| Guardrails: output | **Code checks**: every cited chunk ID must be in the retrieved set, otherwise return "I don't know" and offer a human; Pydantic validation of tool arguments; leak scan (other tenant IDs, system prompt, PII) | LLM self-check | **Code checks now.** A self-check step is a nice-to-have in the brief and can come later. |
| Rate limiting | **Postgres counters**: request limits per user, IP and tenant per minute, plus a **token-based budget counted per LLM call** (router, answer and tool-loop calls each count) per demo user per day, and globally per provider against TPD and TPM | slowapi (in-memory) | **Postgres.** Counters survive Render restarts and sleeps. Each call reserves estimated tokens beforehand and reconciles with the provider's reported usage afterwards. New turns are refused at ~80% of the provider's TPD. |
| Observability | **Langfuse Cloud Hobby** (50k units a month, 30-day retention, open source, LangChain callback) | LangSmith Developer (5k traces a month, 14 days) | **Langfuse**, with roughly 10× more headroom and no vendor tie. Self-hosting it (ClickHouse + Redis + S3) is too heavy for this laptop. **The admin dashboard reads our own tables** (`tool_calls`, `approvals`, `llm_calls` with tokens, cost and latency), never Langfuse. PII is masked before traces are sent. |
| Evaluation | **Own pytest harness** for the deterministic metrics (recall@k, MRR, tool trajectory and approval correctness, attacks blocked) + **Ragas** only for faithfulness and answer relevancy | DeepEval (pytest-native, G-Eval) | **Own harness + Ragas.** Most of the brief's metrics need no LLM judge, so they are cheap, repeatable and run on every PR. The judge model comes from a different provider than the answering model. Results go to `docs/eval/results/*.json` plus a markdown table. |
| Testing | **pytest + pytest-asyncio + httpx `AsyncClient`**; `GenericFakeChatModel` for deterministic graph tests; real Postgres for DB tests | unittest | **pytest.** Tests come first for tenant isolation, approvals and guardrails, as CLAUDE.md requires. Front end: Vitest, plus one Playwright smoke test later. Linting: **ruff** (lint + format) and **mypy**; ESLint + `tsc` on the front end. |
| CI | **GitHub Actions** (unlimited minutes on a public repo) with a `pgvector/pgvector:pg17` service container | none / pre-commit only | **GitHub Actions**, with jobs for lint, types, unit, integration and isolation tests, plus a deterministic eval smoke run on every PR. The full LLM eval runs on manual or nightly dispatch with secrets, to save quota. |
| Deploy (free demo) | **Render free web service** (Docker, models baked into the image; 512 MB per third-party reports, **unconfirmed**; sleeps after 15 min, ~1 min wake-up) | **Oracle Cloud Always Free ARM VM** (24 GB RAM, always on; your account is already set up) | **Your decision: Render is primary (no card, no cost), and Oracle is the fallback if memory tests fail.** The Docker image is built for both `linux/amd64` (Render) and `linux/arm64` (Oracle Ampere), so switching hosts needs no code change. Confirm Render's real RAM limit on its own pricing page or dashboard first. Then the switch trigger, measured in the first milestone, is resident memory above ~90% of that limit with the reranker on, or out-of-memory kills. The SPA goes on Cloudflare Pages, the DB on Neon, traces on Langfuse Cloud. On Oracle you also manage TLS yourself (Caddy) and OS updates. |

### 1b. Hosting and embeddings re-evaluation (your follow-up)

**Hugging Face Spaces, free CPU tier: ruled out.** The CPU Basic hardware (2 vCPU, 16 GB) is still free. However, the official docs now say that Gradio and Docker Spaces on free CPU Basic require a PRO subscription ($9 a month), and a July 2026 forum thread confirms the UI shows Docker as "Paid". Free accounts are limited to static Spaces and ZeroGPU Gradio Spaces. A FastAPI backend can't run there for free. It could host the static SPA, but Cloudflare Pages does that better.

**What the GitHub Student Pack offers for hosting in 2026:**
- **Azure for Students:** $100 for 12 months, renewable while you're a student, and Azure Container Apps' free grant would give 1-2 GiB. **Not chosen**: you picked Render plus Oracle. It's recorded in the hosting ADR as a considered alternative.
- **Heroku:** $13 a month for 24 months. That buys a Basic dyno, but it still has only 512 MB, so it solves nothing that Render doesn't.
- **DigitalOcean:** the $200 credit left the pack after July 31, 2026.

**Hosting embeddings through a free API instead of on the server:**

| Option | Verdict |
|---|---|
| **Local fastembed in the container** (bge-small + MiniLM reranker) | **Recommended.** No network hop, no extra quota, and tenant text stays on our server. On Render's small instance (512 MB, unconfirmed), the reranker sits behind a flag. If memory still fails, the plan is to move to Oracle (your decision), not to change the embedding provider. |
| **Cloudflare Workers AI** (`@cf/baai/bge-small-en-v1.5`, `@cf/baai/bge-reranker-base`; 10k neurons a day, free, hard-capped, no card) | **Best API option, documented but not built.** It serves the *same open model* we run locally, so we could switch without re-indexing (after checking that the vectors match, cosine > 0.99). It's an escape hatch if Oracle ever becomes unavailable. |
| Voyage (large free token allowance, but **3 RPM** without a card) | Ruled out: 3 RPM is unusable for a live demo. |
| Gemini embeddings (free tier) | Ruled out: it shares the Gemini project's quota, free-tier data is used to improve Google products, and it's a proprietary model, so switching later means re-indexing everything. |
| Jina (~100 RPM free key) | Workable, but proprietary: the same re-indexing lock-in. |

**Key point for interviews:** whichever backend serves embeddings, the index and the queries must use the **same model**. So the code has an `Embedder` interface whose implementations are tied to one model ID, and the model ID is stored on every chunk row.

### Orchestration: exactly what goes where

**LangGraph (the workflow)**
- `StateGraph` over a typed state: `messages` (`add_messages` reducer), `tenant_id`, `customer_id`, `intent`, `retrieved` (chunk IDs + scores), `citations`, `pending_action`, `approval_id`.
- **Nodes:**
  - `input_guard` runs the injection and PII checks.
  - `classify_intent` uses structured output: question / order / refund / complaint / other.
  - `rag_answer` does retrieve → rerank → grounded answer → citation check.
  - `order_agent` is a tool-calling loop using `ToolNode` with order lookup and list orders.
  - The refund subgraph runs `collect_details` → `check_refund_policy` (**plain Python rules**) → `approval_gate` (**`interrupt()`**) → `execute_mock_refund` → `notify_outcome`.
  - `escalate` creates a ticket containing the full transcript.
  - `output_guard` runs the output checks.
- **Conditional edges** route on `intent` and on guard results.
- **Checkpointer:** `AsyncPostgresSaver` with `thread_id = conversation_id`, so a conversation survives restarts and Render sleeps.
- **Pause and resume:** the admin's approve or reject endpoint writes the decision to the `approvals` table (the audit record), then calls `graph.ainvoke(Command(resume={...}), config={"thread_id": ...})`.
- **Enforcement in code:**
  - The LLM never gets an "execute refund" tool. Its `request_refund` tool only creates a pending approval.
  - `execute_mock_refund` re-reads the `approvals` row and refuses unless the status is `approved` and an admin ID is set.
  - Nodes re-run from the top on resume, so side effects before `interrupt()` must be idempotent.
  - **Ownership guard:** LangGraph's checkpoint tables have no `tenant_id`, so RLS can't protect them. **Every** path that reads or resumes graph state must first call `load_owned_conversation(principal, conversation_id)`. That covers the chat stream, customer history, the admin conversation view, approve/reject, and any `get_state` call. The guard checks the tenant, and for customers also the customer. A resume uses the `thread_id` from the approval row, never from the request.
  - Isolation tests cover cross-tenant and cross-customer history reads, resume and stream (ADR-0013).
- **Checkpoint pruning:** LangGraph stores a checkpoint per step, which would fill Neon's 1 GB. A scheduled job keeps only the latest few checkpoints per thread.

**LangChain (the components)**
- Chat-model interface and fallbacks.
- `@tool` definitions, with tenant and customer injected through `InjectedState` or runtime config so the LLM never sees them as arguments.
- `with_structured_output` for the classifier and policy extraction.
- Document loaders: PDF via `pypdf`, web via `WebBaseLoader` / `trafilatura`.
- Text splitters: `MarkdownHeaderTextSplitter` + `RecursiveCharacterTextSplitter`.
- `BaseRetriever` wrapper around our own SQL.
- Langfuse callback handler.
- Not used: LangChain vector stores, chains or LCEL "magic", or prebuilt agents for the main flow.

## 2. Risks on this hardware (i5-1235U, 16 GB, no GPU, Windows)

1. **psycopg async on Windows.** psycopg's async mode doesn't work on Windows' default Proactor event loop. You must run a Selector loop (`asyncio.run(..., loop_factory=asyncio.SelectorEventLoop)`, or set the loop for uvicorn explicitly). This is a classic first-day failure; the first milestone must include a smoke test.
2. **Python version and wheels.** 3.14 is viable (Presidio, onnxruntime, spaCy and fastembed support it) but newer across the whole dependency set and the `linux/arm64` platform, so we use 3.13. Check for wheels on all three platforms before adding each new dependency, as CLAUDE.md says.
3. **RAM budget.** `next dev` (if chosen) takes ~1-1.5 GB. The API with ONNX models and spaCy takes ~0.6-1 GB. Add VS Code and a browser on top. That is fine **without Docker Desktop or WSL2, which costs another 2-4 GB**, hence Neon instead of local Postgres. Langfuse and the database stay remote.
4. **CPU-bound work.** Embedding and reranking on a 15 W laptop chip compete with the dev server and thermal-throttle on long runs. Mitigations: cap onnxruntime threads (e.g. 4); the demo corpus is small, a few hundred chunks; batch ingestion. Local LLMs (Ollama, ~3B models) are too slow to sit in the main path, so at most they serve as an offline toy fallback.
5. **Hugging Face cache on Windows.** The model cache uses symlinks, which fall back to copies (with warnings) unless Developer Mode is on. Set a repo-local, gitignored cache directory and pre-download models in a setup script.
6. **Production memory and cold starts on Render (512 MB per third-party reports, unconfirmed: check Render's own pricing page or dashboard first).** The runtime, LangGraph, onnxruntime, two small models and spaCy may hit out-of-memory kills. Measure resident memory in the first milestone. The reranker can be turned off by a flag. If memory fails, move to the Oracle VM (multi-arch image, so no code change). Waking from sleep plus loading the models makes the first request take about a minute, so bake the models into the image and show a "waking up" banner. Oracle's ARM VM needs `linux/arm64` wheels for onnxruntime, psycopg and spaCy; check them in the first milestone.
7. **Free-tier quotas are shared** between dev, eval and the demo, and they change often (sources conflict). Groq's **token** limits (TPM/TPD) bind before its request limits. Mitigations: per-environment keys, a token-based daily budget counted per LLM call, cached eval responses, the deterministic eval on every PR and the LLM eval only on demand.
8. **Neon limits.** Scale-to-zero after 5 minutes adds a cold start to the first query. The 1 GB cap is threatened by checkpoints and vectors (prune checkpoints; 384-dim vectors are small). The worker must use the direct, unpooled connection string for long-held connections.
9. **Langfuse units.** One chat turn can be 10-20 units, so 50k units is only ~3k turns a month. Sample traces in production and send full traces from dev and eval.
10. **File watchers.** Scope `uvicorn --reload` to `backend/src`. Never watch `venv/` or the model cache.

## 3. Open questions

**Answered by the author:**
1. Python version → 3.13, recreate `venv/`.
2. Packaging → uv + `uv.lock`.
3. Frontend → Vite + React SPA.
4. Hosting → Render free as primary, Oracle Always Free VM as the fallback if memory tests fail. The Oracle account is already set up.

**Answered later (2026-11-28, plan 02):** the author confirmed the defaults for 5–8 below (Groq-hosted Prompt Guard 2, Langfuse, public repo, English-only). The affected ADRs (0009, 0015, 0019, 0022) are now plain Accepted. Question 9 stays at its default (one ADR per decision).

5. **Hugging Face account** willing to accept the Llama license for Prompt Guard 2? If not, injection detection uses heuristics plus an LLM check. *Default (revised): Prompt Guard 2 via the Groq API, which needs no Hugging Face licence. Local ONNX needs the licence and is the switch-over. Heuristic fallback.*
6. **Langfuse or LangSmith?** LangSmith has more signal at LangChain-heavy companies; Langfuse has more free headroom. *Default: Langfuse.*
7. **Public GitHub repo?** This affects free CI minutes and whether eval results can be published openly. *Default: public.*
8. **English-only for v1?** This decides the embedding model; bge-small is English-only. *Default: English-only.*
9. **ADR granularity:** one ADR per decision row or grouped by area? *Default: one per decision.*

## 4. ADRs and CLAUDE.md updates (done 2026-11-28)

- `docs/adr/0000-template.md`: the template.
- One file per decision, in table order:
  - `0001-python-3.13-and-uv.md`
  - `0002-fastapi-backend.md`
  - `0003-frontend-vite-react-spa.md`
  - `0004-neon-postgres-pgvector.md`
  - `0005-own-hybrid-retrieval-sql.md`
  - `0006-postgres-skip-locked-job-queue.md`
  - `0007-llm-providers-groq-gemini.md`
  - `0008-llm-abstraction-langchain-interface.md`
  - `0009-embeddings-fastembed-bge-small.md` (includes the embeddings-via-API evaluation from §1b)
  - `0010-reranker-minilm.md`
  - `0011-orchestration-langgraph.md`
  - `0012-auth-own-jwt.md`
  - `0013-multi-tenancy-shared-schema-rls.md`
  - `0014-streaming-sse.md`
  - `0015-guardrails-prompt-injection.md`
  - `0016-guardrails-pii-presidio.md`
  - `0017-guardrails-output-checks.md`
  - `0018-rate-limiting-postgres.md`
  - `0019-observability-langfuse.md`
  - `0020-evaluation-harness-ragas.md`
  - `0021-testing-pytest-ruff-mypy.md`
  - `0022-ci-github-actions.md`
  - `0023-deployment-render-oracle.md` (records HF Spaces, Azure for Students and Heroku as alternatives considered)
- The orchestration ADR includes the node and edge map above as a mermaid diagram.
- `docs/adr/README.md`: an index table (number, title, status).
- CLAUDE.md updated:
  - "Current state" summarises the chosen stack.
  - The Python rules now say 3.13 managed by uv, and note the psycopg Windows event-loop pitfall.
  - The duplicated second half was removed.
- No code was written and no dependencies were installed in this step.

## Verification

- Every ADR has all template sections and cites its sources. Checked by script: all 23 pass.
- The ADR index matches the files.
- Decisions match the approved table, including the author's answers.
- CLAUDE.md has no duplicated sections, and nothing contradicts the brief.

## Sources

- LangGraph interrupts / HITL: https://docs.langchain.com/oss/python/langgraph/interrupts , https://docs.langchain.com/oss/python/langgraph/human-in-the-loop
- LangGraph releases: https://releasebot.io/updates/langchain-ai/langgraph , https://pypi.org/project/langgraph-checkpoint-postgres
- Gemini free tier: https://www.aifreeapi.com/en/posts/gemini-api-rate-limits-per-tier , https://imisofts.com/blog/gemini-api-free-tier-limits/
- Groq free tier: https://community.groq.com/t/what-are-the-rate-limits-for-the-groq-api-for-the-free-and-dev-tier-plans/42 , https://www.developersdigest.tech/rate-limits/groq
- OpenRouter limits: https://openrouter.ai/docs/api/reference/limits ; Cerebras: https://inference-docs.cerebras.ai/support/rate-limits
- Neon free plan: https://neon.com/docs/introduction/free-tier , https://neon.com/guides/neon-vs-supabase-free-plan
- Langfuse pricing: https://langfuse.com/pricing ; LangSmith: https://docs.langchain.com/langsmith/pricing-faq
- Presidio Python cap: https://pypi.org/project/presidio-analyzer ; spaCy: https://pypi.org/project/SpaCy/
- onnxruntime (1.32.0 has cp314 Windows wheels): https://pypi.org/project/onnxruntime ; fastembed 0.9.1: https://pypi.org/project/fastembed
- Groq Prompt Guard 2 22M: https://console.groq.com/docs/model/meta-llama/llama-prompt-guard-2-22m ; Groq rate limits: https://console.groq.com/docs/rate-limits
- PyTorch 3.14: https://pypi.org/project/torch
- psycopg-binary / asyncpg wheels: https://pypi.org/project/psycopg-binary , https://pypi.org/project/asyncpg
- Procrastinate / arq: https://pypi.org/pypi/procrastinate , https://lab.abilian.com/Tech/Python/Useful%20Libraries/Job%20queues
- Ragas vs DeepEval: https://www.analyticsvidhya.com/blog/2026/07/rag-evaluation-frameworks/ , https://buttondown.com/ultradune/archive/eval-006-llm-evaluation-tools-ragas-vs-deepeval
- Embedding models: https://zc277584121.github.io/rag/2026/03/20/embedding-models-benchmark-2026.html , https://supermemory.ai/blog/best-open-source-embedding-models-benchmarked-and-ranked/
- Guardrails / Prompt Guard 2: https://dev.to/james_oconnor_dev/i-put-6-llm-guardrail-tools-inline-and-measured-what-they-cost-me-here-is-the-latency-vs-recall-433g , https://www.premai.io/blog/production-llm-guardrails-nemo-guardrails-ai-llama-guard-compared/
- Hosting: https://render.com/hosting/fastapi , https://flaviocopes.com/hosting-free-tiers.md , https://snapdeploy.dev/state-of-free-hosting
- HF Spaces Docker now paid on free hardware: https://huggingface.co/docs/hub/en/spaces-overview , https://discuss.huggingface.co/t/docker-sdk-now-marked-as-paid-when-creating-a-new-space/177580
- GitHub Student Pack 2026: https://perkstack.co/blog/github-student-pack-guide , https://getstudentperks.com/guides/free-cloud-credits-for-students
- Azure Container Apps free grant: https://azure.microsoft.com/en-gb/pricing/details/container-apps/
- Voyage rate limits: https://docs.voyageai.com/docs/rate-limits , https://www.mongodb.com/docs/voyageai/management/rate-limits/
- Cloudflare Workers AI pricing: https://developers.cloudflare.com/workers-ai/platform/pricing/
- Free embedding APIs: https://www.ainomam.com/post/embedding-model-api-free-2026 , https://www.edenai.co/post/top-free-embedding-tools-apis-and-open-source-models
- Vercel Hobby limits: https://vercel.com/docs/plans/hobby-plan , https://vercel.com/docs/functions/limitations
