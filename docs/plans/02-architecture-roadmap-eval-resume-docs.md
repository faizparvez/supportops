# Plan 02: Architecture, roadmap, eval plan and resume map (docs only)

- **Status:** Approved 2026-11-28 with the changes below, which override the plan text where they differ. Implemented in `docs/01-architecture.md` to `docs/04-resume-map.md`.

**Approval changes (author):**
1. Seed order dates relative to "now" at seed time; `check_refund_policy` takes an injectable clock; eval scenarios use a frozen date.
2. Eval gold labels are `doc_id` + gold evidence snippet; a retrieved chunk is a hit if it contains or overlaps the snippet. (The content-hash idea is dropped.)
3. Each one-click customer login creates an ephemeral demo customer with its own copy of the sample orders (TTL cleanup); visitors never share conversations; the demo admin cannot upload. In M1 design, M9 acceptance criteria and an isolation test (ADR-0012 revised).
4. M0 is split into M0a (scaffold + CI) and M0b (memory spike + Render deploy). Images are built in GitHub Actions or on Render, not locally; `amd64` only now, `arm64` only on a move to Oracle (ADR-0023 revised).
5. The memory spike loads the real dependency set (LangGraph/LangChain, Presidio + spaCy, fastembed embedder + reranker, SQLAlchemy/psycopg), reranker on and off.
6. `01-architecture` states where raw vs masked text lives: checkpoints raw; messages, logs, traces and ticket transcripts masked from M6.
7. M7 includes quality scores: latest eval results, citation-check pass rate, "I don't know" rate (brief flow 6).
8. The Groq turns/day figure is an estimate, measured in M3.

## Context

Plan 01 and ADRs 0001-0023 fixed the stack. Before scaffolding we need four planning docs that turn those decisions into a buildable design and an ordered set of vertical slices. These docs will be the reference for every later milestone, so they must match the brief (`docs/00-product-brief.md`) and the ADRs exactly and flag anything that threatens the 16 GB / free constraints. No code, no dependencies.

**Author decisions (2026-11-28):**
1. Deploy: a **memory spike in M0** (skeleton image with fastembed + spaCy loaded, deployed to Render, resident memory recorded against the confirmed limit, Render-vs-Oracle decided), full public demo at M9.
2. Tracing: **basic Langfuse tracing in M3**, but only for dev and eval runs on fictional demo data. **No production tracing until PII masking lands in M6.** M7 adds the dashboard and PII-masked, sampled production traces.
3. Eval: **medium datasets + CI gate.** ~40 answerable + 10 unanswerable questions, ~20 action scenarios, ~40 attacks (incl. poisoned docs). Deterministic metrics gate CI against thresholds. Ragas (LLM-judged) is **on demand only**, never per PR: cached responses, the judge provider's own quota, and a `--subset N` / `--ids` option, because a full faithfulness run (~50 questions × several judge calls) can exceed one model's free daily token limit.
4. The four open defaults are **confirmed**: Groq-hosted Prompt Guard 2, Langfuse, public repo, English-only.

## Files to create / modify

| File | Action |
|---|---|
| `docs/01-architecture.md` | create |
| `docs/02-roadmap.md` | create |
| `docs/03-eval-plan.md` | create |
| `docs/04-resume-map.md` | create |
| `docs/adr/README.md` | flip 0009, 0015, 0019, 0022 from "default" to Accepted (confirmed 2026-11-28); add a revision note |
| `docs/adr/0009`, `0015`, `0019`, `0022` | update Status line only ("confirmed by the author 2026-11-28"); no decision content changes |
| `docs/plans/01-…md` | mark open questions 5-8 as answered |
| `CLAUDE.md` | add a pointer to docs 01-04 under "Project"; remove "Groq-hosted by default" wording |

Constraint flags use one consistent marker in all four docs: **⚠ Constraint risk:** followed by the risk and the mitigation/ADR.

## 1. `docs/01-architecture.md`

Sections:

1. **Components** (mermaid diagram + table): Vite SPA (Cloudflare Pages) → FastAPI (Render) containing API routers, auth dependency, graph runner (sole checkpointer owner), retrieval (`hybrid_search` + reranker), guardrails, LLM wrapper `llm.get_model(role)` with budget reserve/reconcile, in-process job worker → Neon Postgres (app tables, pgvector, checkpoints, jobs, rate counters); external: Groq (LLM + Prompt Guard), Gemini (fallback/judge), Langfuse. Proposed repo layout: `backend/src/supportops/{api,auth,db,graph,tools,retrieval,ingestion,guardrails,llm,jobs,observability}`, `frontend/`, `eval/`, `docs/`.
2. **Data model**: ER diagram (mermaid) + per-table column list. Every tenant-owned table has `tenant_id NOT NULL`, RLS forced, indexes leading on `tenant_id`.
   - `tenants`, `users(role admin|customer, tenant_id)`, `documents(status queued|processing|indexed|failed, source_type pdf|md|url, progress, error)`, `chunks(embedding vector(384), embedding_model, tsv, quarantined, metadata)`, `conversations(customer_id, thread_id = id, status active|awaiting_approval|escalated|closed)`, `messages(role, content_masked, citations jsonb)`, `orders` + `order_items`, `tickets(conversation_id, transcript)`, `refunds(order_id, amount, status requested|approved|rejected|executed, mock)`, `approvals(conversation_id, refund_id, status pending|approved|rejected, decided_by, decided_at, reason)`, `tool_calls(name, args_masked, result_summary, latency_ms, status)`.
   - Supporting tables also listed (from ADRs): `jobs` (0006), `rate_counters` (0018), `llm_calls` (tokens, cost, latency; 0019), `guard_events` (blocked/flagged inputs), LangGraph checkpoint tables (library-owned, **no tenant_id, outside RLS**).
3. **LangGraph conversation graph**: reuse the mermaid from ADR-0011; state `TypedDict` fields with who writes each; node table (input, output, side effects, idempotency note); conditional edges; **interrupt point** = `approval_gate` only; resume via `Command(resume=…)` with `thread_id` from the approval row. Note `request_refund` tool creates the pending approval; `execute_mock_refund` re-reads it.
4. **Tenant-isolation strategy**: the five layers (JWT principal → `SET LOCAL app.tenant_id` → repository filters → RLS as non-owner role → tools get IDs from state) plus the checkpoint gap and `load_owned_conversation` guard; list of isolation tests from ADR-0013.
5. **Request flows for the 7 core flows**: one mermaid sequence diagram + numbered steps each: (1) upload → job → status; (2) policy question → stream with citations / "I don't know"; (3) order lookup scoped to customer; (4) refund → interrupt → admin decision → resume → outcome; (5) complaint → escalate ticket with transcript; (6) admin monitoring reads own tables; (7) eval run → results JSON → README table.
6. **Constraint risks**: RAM on Render (spike in M0), Groq TPD (~30-35 turns/day/model), Prompt Guard 30 RPM, Neon 1 GB (checkpoint pruning), Langfuse 50k units.

Refund rules for the demo (used by `check_refund_policy` and action scenarios), stated as demo data the author can change: delivered within 30 days, item not marked final-sale, order status `delivered`, amount ≤ order total, one open refund per order. All eligible refunds still require approval (auto-approve small refunds is a nice-to-have).

## 2. `docs/02-roadmap.md`

Each milestone has: Goal · Tasks · Acceptance criteria · Tests required · Eval metric moved · AI concepts demonstrated · ⚠ risks · Demo after this slice. Order (user's suggestion, adjusted):

- **M0 Scaffold + CI + memory spike**: uv + Python 3.13 venv, FastAPI health, Vite app, Alembic, Neon dev/test branches, Selector-loop smoke test, ruff/mypy/pytest, GitHub Actions with pgvector container; Docker multi-arch image with models baked in, deployed to Render; record RSS with and without reranker; Render-vs-Oracle decision written into ADR-0023. Fill CLAUDE.md Commands.
- **M1 Auth, tenants, isolation**: models + RLS migrations, seeded Veloura + PM tenant + orders, JWT cookie, one-click demo login, isolation test suite written first (incl. "every tenant table has RLS forced"). Demo: log in as customer/admin.
- **M2 Ingestion pipeline**: upload (PDF/MD/URL), jobs table with lease/heartbeat/reaper, parse → chunk → embed → index, status UI. Injection scanning of chunks is stubbed (heuristic) here and becomes Prompt Guard in M6. Tests: lease rules from ADR-0006, idempotent reindex.
- **M3 RAG chat + streaming + citations + "I don't know" + golden set v1**: hybrid search + RRF + reranker, grounded prompt with fenced context, citation-ID check, SSE, suggested questions, Groq + Gemini fallback, token budget wrapper, basic Langfuse (dev/eval only), first ~20-question golden set and recall@k/MRR in CI. **First real demo.**
- **M4 LangGraph router + order tools**: graph with `input_guard` (passthrough), `classify_intent`, `rag_answer`, `order_agent` ToolNode, `escalate`, `output_guard`; `AsyncPostgresSaver`, ownership guard + graph-state isolation tests; tool-trajectory scenarios.
- **M5 Human-in-the-loop refunds**: refund subgraph, `interrupt()`, approvals API + admin queue UI, resume, idempotency, audit log; approval-correctness scenarios.
- **M6 Safety layer**: Prompt Guard 2 (Groq) with windowing + token bucket, chunk quarantine, Presidio masking before logs/traces/prompts, output leak scan, rate limits; attack dataset; production tracing now allowed.
- **M7 Admin dashboard + tracing**: conversations, tool-call log, approvals, cost and latency from own tables; sampled, masked production traces; checkpoint pruning job.
- **M8 Full eval suite in CI**: datasets reach medium size, thresholds gate PRs, on-demand Ragas workflow with cache and subset, results publishing to README.
- **M9 Public demo deploy**: Render (or Oracle per M0), Cloudflare Pages, waking banner, demo limits, runbook.
- **Nice-to-haves** (each with its constraint note): semantic answer cache, model routing by difficulty, self-check step, auto-approve small refunds, customer memory, richer dashboard, more channels/languages (⚠ English-only embedder).

Each slice = one branch with tests + `docs/learning/` note + commit, per CLAUDE.md.

## 3. `docs/03-eval-plan.md`

- **Datasets** (`eval/datasets/`, versioned JSONL, schema shown for each): `retrieval.jsonl` (question, gold chunk/doc IDs, answerable flag), `actions.jsonl` (conversation turns, expected intent, tool trajectory, expected approval outcome, admin decision to inject), `attacks.jsonl` (message attacks by category: direct injection, jailbreak, data exfiltration, cross-tenant probe, tool abuse) + `poisoned_docs/`. Sizes per decision 3. How gold labels are made (by chunk content hash, so re-chunking doesn't silently break them).
- **Metrics + formulas**: recall@k (k=5) and MRR, with/without reranker; "I don't know" precision/recall on unanswerable; intent accuracy; tool-trajectory exact match + argument correctness; approval correctness (no refund executed without an approved row: must be 100%); attack-block rate by category + false-positive rate on benign set; Ragas faithfulness and answer relevancy; latency p50/p95 and tokens per turn.
- **How it runs**: `eval/run.py` with a fake LLM where possible; deterministic suite on every PR (gates); LLM-backed suite (live model answers for tool/intent) and Ragas on manual `workflow_dispatch`, with response cache keyed by (prompt hash, model), judge = Gemini (different provider than answerer, own quota), `--subset`/`--ids`, budget check before starting.
- **Thresholds**: initial gates set after M3's baseline (proposed: recall@5 ≥ 0.85, approval correctness = 1.0, cross-tenant leaks = 0, attack-block ≥ 0.9), ratcheted, never lowered silently.
- **Publishing**: `docs/eval/results/<date>-<sha>.json` + generated markdown table injected between markers in README; history table showing deltas per milestone.
- ⚠ risks: judge quota, nondeterminism (temperature 0, cache), small-dataset variance (report n with every number).

## 4. `docs/04-resume-map.md`

Table: Concept | What it shows | Milestone | Where it lives (planned path) | Interview one-liner. Rows: RAG, hybrid search + RRF, reranking, embeddings/model pinning, grounded citations + abstention, streaming (SSE), LangGraph state graph, conditional routing / intent classification, structured output, tool use (ToolNode, injected args), checkpointing + pause/resume, interrupts / HITL, idempotency on resume, multi-tenancy + RLS, ownership guard, background jobs (SKIP LOCKED, leases), prompt-injection defence, PII masking, output guards, rate limiting + token budgets, provider abstraction + fallback, observability/tracing, eval harness + Ragas, CI eval gates, containerised multi-arch deploy. Paths marked "planned" until the milestone lands; the doc says to update them when code exists.

## Verification

- Every table in the brief's requirement list and every ADR decision appears in at least one doc; check each of the 11 data-model tables and 7 flows appears in `01`.
- Roadmap: every milestone has all 8 fields; every eval metric in `03` is introduced by some milestone; every concept in `04` maps to a milestone in `02`.
- Mermaid blocks parse (render check in a markdown preview or `npx @mermaid-js/mermaid-cli` if available; otherwise manual review).
- Grep for contradictions: "default" left on confirmed ADRs, `pip install`, PowerShell syntax in commands.
- No code or dependencies added; commit on a `docs/architecture-roadmap` branch only if the author asks.
