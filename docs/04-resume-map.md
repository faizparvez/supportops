# 04: Resume map

- **Status:** Approved 2026-11-28 (plan 02).
- **Purpose:** for each concept on the resume, where it is built, where the code lives, and how to explain it in one breath.
- **Paths for M0a–M5 are real files.** Rows for M6–M9 are still planned (layout in `docs/01-architecture.md` §1) and carry a *(planned)* marker. When a milestone lands, replace the planned path with the real file and drop the marker. Longer explanations and interview questions go in local, gitignored study notes in `docs/learning/`.

## Core AI engineering

| Concept | What it shows | Milestone | Where it lives | Interview one-liner |
|---|---|---|---|---|
| RAG | Answers grounded in the tenant's own documents | M3 | `backend/src/supportops/chat/handler.py`, `chat/prompt.py` (the graph's `rag_answer` node is `graph/nodes/rag.py`) | "Retrieve, rerank, answer only from fenced context, then verify citations in code." |
| Hybrid search + RRF | Vectors miss exact terms (order IDs, SKUs); full-text misses paraphrases | M3 | `backend/src/supportops/db/repositories/search.py` (`hybrid_search`), `retrieval/fusion.py` (`rrf_fuse`) | "Two top-k lists, fused by reciprocal rank, so neither score scale dominates." |
| Cross-encoder reranking | Precision on the final 5 | M3 | `backend/src/supportops/retrieval/reranker.py`, `retrieval/retriever.py` | "Bi-encoder for recall over everything, cross-encoder for precision over 20." Lift measured on/off. |
| Embeddings + model pinning | CPU ONNX embeddings; index and query must use the same model | M2 | `backend/src/supportops/retrieval/embedder.py` (`INDEX_MODEL_ID`, `Embedder`), `jobs/worker.py` (`prepare`, `complete`), `chunks.embedding_model`, `backend/tests/integration/test_real_model.py` | "The model ID is stored on every chunk, and the worker refuses to mix models in one tenant." |
| Chunking / ingestion | Header-aware splitting, PDF and Markdown loaders, hostile-file limits | M2 | `backend/src/supportops/ingestion/` (`filetypes.py`, `loaders.py`, `chunking.py`, `errors.py`), `api/documents.py`, `seed/documents/` | "Split on headings first so a chunk is one policy section, and keep the heading path for citations." |
| Citations + abstention | Honest "I don't know" | M3 | `backend/src/supportops/chat/citations.py` (citation check), `chat/abstain.py` | "If a cited label isn't in the retrieved set, the answer is replaced, in code." |
| Streaming | Token-by-token answers with citation and tool events | M3 | `backend/src/supportops/api/chat.py` (SSE), `chat/events.py`, `frontend/src/lib/sse.ts`, `frontend/src/pages/ChatPage.tsx` | "SSE over POST; the graph's stream modes map to event types." |
| Provider abstraction + fallback | No vendor lock; survive rate limits | M3 | `backend/src/supportops/llm/factory.py`, `llm/budgeted.py` | "Models are chosen by role in config; three Groq models fall back in order, then Gemini." |
| Token budgets / cost control | Free quotas shared by visitors | M3 | `backend/src/supportops/llm/budget.py`, `llm/tracker.py`, `ratelimit/counters.py` (`rate_counters`) | "Reserve estimated tokens before each call, reconcile with reported usage after." |

## Agents and workflows

| Concept | What it shows | Milestone | Where it lives | Interview one-liner |
|---|---|---|---|---|
| LangGraph state graph | Explicit, testable workflow instead of one big prompt | M4 | `graph/builder.py`, `graph/state.py`, `graph/context.py` | "Every route is an edge I can unit-test with a fake model." |
| Intent classification + routing | Question / order / refund / complaint | M4 | `graph/nodes/classify.py` | "Structured output into a Literal, then conditional edges." |
| Structured output | Typed LLM results | M4–M5 | `graph/nodes/classify.py`, `graph/nodes/refund.py` (`collect_details`, phase C), `llm/factory.py` | "`with_structured_output` into Pydantic, validated before use." |
| Tool use | Order lookup, list orders, tickets, refund request, escalate | M4–M5 | `graph/tools.py` (`run_tool`), `graph/nodes/orders.py`, `db/repositories/orders.py` | "Tools take business args only; tenant and customer are injected from state." |
| Checkpointing / durable state | Conversations survive restarts and sleeps | M4 | `graph/runner.py` (`AsyncPostgresSaver`) | "thread_id = conversation_id in Postgres; the runner is the only checkpointer user." |
| Interrupts / human-in-the-loop | Refunds pause for an admin | M5 | `backend/src/supportops/graph/nodes/refund.py` (`approval_gate`), `refunds/decisions.py`, `api/approvals.py`, `graph/runner.py` (`resume`) | "`interrupt()` pauses; the decision is committed first, then `Command(resume)` wakes the thread, and the wake-up carries no decision." |
| Enforcement in code, not prompts | The AI can't move money | M5 | `graph/nodes/refund.py` (`execute_mock_refund`), `refunds/service.py`, `refunds/policy.py` | "There's no execute tool; the executor re-reads the approval row and refuses otherwise, and only that function writes `executed`." |
| Idempotent side effects on resume | Nodes re-run after an interrupt | M5 | `refunds/service.py` (`request_refund`, `complete_outcome`), `db/repositories/refunds.py`, migration `0006` (`uq_refunds_one_open`) | "Resume replays the node, so the insert is `ON CONFLICT DO NOTHING` on a partial unique index and the outcome is guarded by `completed_at`." |
| One writer per conversation | A customer turn and an admin resume never overlap | M5 | `chat/lock.py`, `api/chat.py`, `refunds/decisions.py` | "A session advisory lock on its own `NullPool` connection: closing it frees the lock, and the pool can't starve." |
| Deterministic business rules | Refund policy as plain Python with an injectable clock | M5 | `refunds/policy.py`, `refunds/templates.py` | "Rules decide eligibility; the LLM only collects the details, and every customer-facing refund message is a fixed template." |
| Scoped admin on a shared demo | The demo admin sees one visitor's refunds | M5 | `auth/scope.py`, `auth/tokens.py` (`demo_customer_id`), `api/demo.py` | "A signed claim from the visitor's own session, never from the request, and it expires with the customer." |
| Polling for a result another request produces | The customer sees the admin's decision without a push channel | M5 | `frontend/src/hooks/useConversationPoll.ts`, `frontend/src/pages/ChatPage.tsx`, `api/chat.py` (`GET /conversations/{id}`) | "The resume runs in the admin's request, so the customer's tab polls the `messages` table: 4 s, then 15 s, and at once on focus; a 429 never stops the timer." |
| Approvals queue UI | Admin approves or rejects with a reason and can retry a half-finished decision | M5 | `frontend/src/components/admin/ApprovalsQueue.tsx`, `frontend/src/api/approvals.ts`, `frontend/src/pages/AdminPage.tsx` | "Everything customer-written renders as text; Retry repeats the saved decision, and the server is idempotent." |
| Escalation / handoff | Ticket with full transcript | M4 | `graph/nodes/escalate.py`, `db/repositories/tickets.py` | "The transcript is built server-side, never by the model." |

## Safety and security

| Concept | What it shows | Milestone | Where it lives | Interview one-liner |
|---|---|---|---|---|
| Multi-tenancy with RLS | Hard isolation, defence in depth | M1 | `backend/src/supportops/db/session.py` (`tenant_session`), `backend/migrations/versions/20261220_0002_tenants_users_orders.py` (policies), `backend/tests/integration/test_rls_raw_sql.py`, `test_repository_isolation.py`, `test_customer_isolation.py` | "The app filters, and the database refuses anyway." |
| Ownership guard for graph state | Checkpoint tables sit outside RLS | M4 | `graph/runner.py`, `db/repositories/conversations.py` (`load_owned_conversation`) | "RLS can't see checkpoints, so nothing reaches them without a verified OwnedConversation." |
| Ephemeral demo users | Public demo without shared data | M1, M9 | `backend/src/supportops/api/demo.py`, `demo/login.py`, `demo/cleanup.py` | "Each visitor gets a throwaway customer with their own copy of the orders and a TTL." |
| Auth (authN vs authZ) | JWT claims, roles, CSRF | M1 | `backend/src/supportops/auth/` (`tokens.py`, `dependencies.py`, `csrf.py`, `passwords.py`) | "The JWT says who you are; dependencies decide what you can touch." |
| Prompt-injection defence | Direct and indirect (via documents) | M6 | `guardrails/injection.py`, `ingestion/pipeline.py` (quarantine) *(planned)* | "Detection is a layer; permissions are the wall." |
| PII masking | Masked logs, traces, transcripts | M6 | `guardrails/pii.py` *(planned)* | "Checkpoints keep raw text for the model; every human-facing or third-party copy is masked." |
| Output guards | Citation validity, leak scan | M3, M6 | `guardrails/output.py` *(planned)* | "Cheap deterministic checks before any LLM self-check." |
| Rate limiting | Abuse control that survives restarts | M3, M6 | `backend/src/supportops/ratelimit/limits.py` (chat per IP, login per IP and account), `ratelimit/counters.py` | "One upsert per window in Postgres; 429 with Retry-After." |

## Quality, operations and systems

| Concept | What it shows | Milestone | Where it lives | Interview one-liner |
|---|---|---|---|---|
| Eval harness + golden datasets | Measured quality, regressions caught | M3, M8 | `eval/run.py`, `eval/datasets/retrieval.jsonl`, `eval/metrics.py`, `eval/llm_suite.py` | "Gold labels are doc + evidence snippet, so they survive re-chunking." |
| Retrieval metrics (recall@k, MRR) | Retrieval measured separately from generation | M3 | `eval/metrics.py`, `eval/deterministic.py` | "If retrieval is wrong, no prompt fixes the answer, so I measure it first." |
| Agent evals (trajectory, approvals) | Tool use and HITL correctness | M4–M5, M8 | `eval/actions.py`, `eval/datasets/actions.jsonl`, `eval/metrics.py` (`intent_accuracy`, `trajectory_match`, `approval_correctness`) | "Scripted LLM, real graph and database: approval correctness must be 100% and it's checked from the DB, not the text." |
| Attack evals | Attack-block rate per category and layer | M6, M8 | `eval/metrics/attacks.py` *(planned)* | "Each attack has a machine-checkable success condition, so no judge is needed." |
| LLM-as-judge (Ragas) | Faithfulness, answer relevancy | M8 | `eval/ragas_suite.py` *(planned)* | "Judge from a different provider, cached, on demand, because it's quota-heavy." |
| CI eval gates | Regressions fail the PR | M8 | `.github/workflows/ci.yml`, `eval/thresholds.toml` *(planned)* | "Deterministic metrics gate every PR; judged ones are reported." |
| Observability / tracing | Debugging the graph | M7 | `observability/langfuse.py` *(planned; moved from M3, ADR-0019 revised)* | "Langfuse for developer traces; the dashboard reads our own tables." |
| Cost, latency, quality dashboard | Brief flow 6 | M7 | `api/admin_dashboard.py`, `frontend/src/admin/` *(planned)* | "Tokens × price from `llm_calls`; citation-pass and I-don't-know rates from `answer_checks`." |
| Background jobs (SKIP LOCKED, leases) | Reliable ingestion without Redis | M2 | `backend/src/supportops/jobs/worker.py`, `jobs/__main__.py`, `db/repositories/jobs.py` (`claim_next_job`, `fence_job`), `backend/tests/integration/test_worker_leases.py` | "Claim with SKIP LOCKED, expired leases are re-queued with backoff, and completion is fenced on the worker ID." |
| CPU model serving + memory budgeting | Fits a free host | M0b | `backend/src/supportops/spike/`, `scripts/measure_rss.sh`, `docs/adr/0023-deployment-render-oracle.md` (measurements) | "I measured RSS with the reranker on and off before choosing the host." |
| Containerised deploy | Free public demo | M0b, spec 05, M9 | `Dockerfile`, `.github/workflows/ci.yml` (`image`, `deploy` jobs), `deploy/compose.yaml`, `deploy/Caddyfile`, `deploy/deploy.sh`, `docs/adr/0025-azure-vm-host.md`, `docs/runbook-azure-vm.md` | "Image built in CI, models baked in, host chosen by a measured trigger; each green SHA is pushed to the VM over a forced-command SSH key and rolled back if `/health` fails inside the container." |
