# 01: Architecture

- **Status:** Approved 2026-11-28 (plan 02). Implemented up to M5; later paths are planned.
- **Sources of truth:** `docs/00-product-brief.md` (what), `docs/adr/` (why each choice). If this document and an ADR disagree, the ADR wins and this document is fixed.

Constraint risks are marked **⚠ Constraint risk:** throughout. They are collected in §7.

## 1. Components

```mermaid
flowchart LR
    subgraph Browser
        SPA[Vite + React SPA<br/>served by FastAPI, one origin]
    end
    subgraph API["FastAPI container (Azure VM, behind Caddy; ADR-0025)"]
        R[API routers<br/>auth, demo, orders, documents, conversations + chat SSE]
        CH[Chat handler<br/>linear in M3, graph from M4]
        AUTH[Auth dependency<br/>JWT cookie → Principal]
        GR[Graph runner<br/>sole owner of checkpointer]
        RET[Retrieval<br/>hybrid_search + reranker]
        GUARD[Guardrails<br/>injection, PII, output, rate limits]
        LLM[llm.get_model role<br/>BudgetedModel per slot + with_fallbacks<br/>daily pool reserve / settle]
        W[Job worker<br/>lifespan task, or python -m supportops.jobs]
        EMB[fastembed<br/>bge-small + MiniLM-L6]
    end
    subgraph Neon["Neon Postgres (free)"]
        APP[(app tables + RLS)]
        VEC[(chunks: pgvector + tsvector)]
        CK[(LangGraph checkpoints<br/>outside RLS)]
        JOBS[(jobs, rate_counters, llm_calls)]
    end
    GROQ[Groq<br/>3 answer models + Prompt Guard 2]
    GEM[Gemini Flash-Lite<br/>fallback + eval judge]
    LF[Langfuse Cloud<br/>traces]

    SPA -- "HTTPS + SSE" --> R
    R --> AUTH
    R --> CH
    CH --> RET
    CH --> LLM
    R --> GR
    GR --> RET --> VEC
    RET --> EMB
    GR --> GUARD
    GR --> LLM --> GROQ
    LLM --> GEM
    GUARD --> GROQ
    GR --> CK
    R --> APP
    W --> JOBS
    W --> EMB
    W --> VEC
    LLM -. "from M7: dev/eval, then sampled" .-> LF
```

| Component | Responsibility | ADR |
|---|---|---|
| SPA | Customer chat (SSE via `fetch` + `ReadableStream`), suggested questions, admin dashboard, "waking up" banner | 0003, 0014 |
| API routers | HTTP surface; every route gets a `Principal` from the auth dependency | 0002, 0012 |
| Auth | argon2 passwords, HS256 JWT in an httpOnly `SameSite=Lax` cookie, CSRF token bound to the session, role dependencies, one-click demo login | 0012, 0024 |
| Chat handler (M3) | `chat/handler.py`'s `answer_turn`: history and user message, retrieve, abstain before the LLM, prompt, stream, citation check, save; takes an `OwnedConversation`. The graph replaces it in M4 | 0011, 0014 |
| Graph runner (M4) | Builds and runs the LangGraph `StateGraph`; the **only** module that touches the checkpointer; takes an `OwnedConversation`, never a raw ID | 0011 |
| Retrieval | `hybrid_search` (vector top-k + full-text top-k, fused with RRF), optional cross-encoder rerank 20 → 5, wrapped as `ChunkRetriever(BaseRetriever)`, fixed to one tenant when built (`for_principal`) | 0005, 0009, 0010 |
| Guardrails | Prompt Guard 2 (Groq), Presidio masking, deterministic output checks (M6). Postgres rate limits since M3 (`ratelimit/`: per-IP chat messages, login attempts, model pools) | 0015–0018 |
| LLM wrapper | `llm.get_model(role)` (M3: `answer`; M4 adds `router`, later `judge`). Each model sits in a `BudgetedModel` that reserves in its own daily pool before calling, releases on a provider error before the first chunk and settles the reported usage after; the slots (three Groq models, then Gemini) are joined by `.with_fallbacks()`. `LlmCallTracker` writes one `llm_calls` row per call | 0007, 0008, 0018 |
| Job worker | `SKIP LOCKED` claim per tenant, a lease set once at claim (no heartbeat since M2, ADR-0006 revised), lease expiry with backoff, fenced completion; runs ingestion (`jobs/worker.py`). A lifespan task woken by uploads, or `python -m supportops.jobs [--drain]`. Checkpoint pruning joins it later; demo-user cleanup stays a lifespan task in `demo/cleanup.py` | 0006 |
| Neon Postgres | Everything: relational data, vectors, checkpoints, jobs, counters | 0004, 0013 |
| Langfuse | Developer traces, from M7 (ADR-0019 revised). The admin dashboard never reads it | 0019 |

**Repo layout** (as built through M3; `graph/`, `tools/`, `guardrails/`, `policy/` and `observability/` arrive with M4-M7)

```
backend/
  src/supportops/
    api/            # routers: auth, demo, orders, documents, chat (conversations + SSE messages), health, spike
    auth/           # principal, jwt, passwords, csrf
    chat/           # ownership guard, handler (linear turn), prompt, citations, abstain, events, services
    db/             # engine, session (SET LOCAL app.tenant_id), models, repositories/ (incl. search.py)
    demo/           # one-click demo login, client IP hashing, cleanup loop
    ingestion/      # loaders, chunking, pipeline
    jobs/           # worker (SKIP LOCKED, leases, fenced completion), `python -m supportops.jobs`
    llm/            # pools, budget, tracker, BudgetedModel, factory (get_model, stream_answer)
    ratelimit/      # counters (one atomic upsert), limits (chat per IP, login per IP and account)
    retrieval/      # embedder, reranker, fusion (RRF), model cache, ChunkRetriever
    seed/           # sample tenants, orders, documents, starter questions
    spike/          # M0b memory spike, kept until M9 at the latest
    clock.py        # get_clock dependency, frozen in tests
    # later: graph/ (M4), tools/ (M4-M5), guardrails/ (M6), policy/ (M5), observability/ (M7)
  migrations/       # Alembic
  tests/            # unit, integration (isolation probes feed the CI leak count), support/
frontend/           # Vite + React + TS (pages: login, orders, chat, admin)
eval/               # datasets/, run.py (--suite deterministic | llm), metrics, llm_suite
docs/
```

## 2. Data model

Every tenant-owned table has `tenant_id uuid NOT NULL`, `ENABLE` + `FORCE ROW LEVEL SECURITY`, the policy `tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid`, and indexes that lead on `tenant_id` (ADR-0013). With the setting missing or empty, the policy matches no row instead of raising an error. A test asserts this for every table that has a `tenant_id` column.

```mermaid
erDiagram
    tenants ||--o{ users : has
    tenants ||--o{ documents : owns
    documents ||--o{ chunks : split_into
    users ||--o{ conversations : "customer starts"
    conversations ||--o{ messages : contains
    users ||--o{ orders : places
    orders ||--o{ order_items : contains
    conversations ||--o{ tickets : escalates_to
    orders ||--o{ refunds : "refund requested on"
    refunds ||--|| approvals : "gated by"
    conversations ||--o{ approvals : pauses_on
    conversations ||--o{ tool_calls : logs
```

| Table | Key columns | Notes |
|---|---|---|
| `tenants` | `id`, `name`, `slug`, `settings jsonb` | Not RLS-scoped (looked up by slug at login). Two rows: Veloura Outfitters, the PM-app tenant |
| `users` | `id`, `tenant_id`, `email`, `password_hash`, `role` (`admin`\|`customer`), `is_demo`, `can_upload`, `expires_at`, `ip_hash`, `created_at` | `expires_at` and `ip_hash` are set only for ephemeral demo customers (§4.3). `ip_hash` is a keyed hash, never the raw IP. `can_upload` is read on every upload request |
| `documents` | `id`, `tenant_id`, `title`, `filename`, `source_type` (`pdf`\|`md`), `content bytea` (the upload, kept only until `indexed` or `failed`), `content_sha256`, `size_bytes`, `status` (`queued`\|`processing`\|`indexed`\|`failed`), `error` (fixed messages only), `uploaded_by`, `created_at`, `updated_at`, `indexed_at` | Status mirrors the job state (ADR-0006). M2 slim: no `url` type, `source_uri` or `progress`; URL ingestion is deferred and `progress` arrives with M6's scan |
| `chunks` | `id`, `tenant_id`, `document_id`, `ordinal`, `text`, `embedding vector(384)`, `embedding_model`, `tsv tsvector` (generated from `text`), `metadata jsonb` (page, heading path), `created_at` | HNSW index on `embedding` (cosine), GIN on `tsv`. The worker refuses to mix `embedding_model` in a tenant. `quarantined` and `guard_score` arrive with M6's migration; quarantined chunks will never be retrieved |
| `conversations` | `id` (= LangGraph `thread_id` from M4, random UUID), `tenant_id`, `customer_id`, `status` (`active`\|`awaiting_approval`\|`escalated`\|`closed`), `intent_last`, `created_at`, `updated_at` | RLS-covered anchor for the ownership guard. Built in M3 (migration `0004`): `UNIQUE (tenant_id, id)`, FK `(tenant_id, customer_id) → users ON DELETE CASCADE`, index `(tenant_id, customer_id, created_at)`. A customer may hold `CHAT_MAX_CONVERSATIONS_PER_CUSTOMER` (20); `POST /conversations` locks the customer's `users` row so parallel creates can't pass it |
| `messages` | `id`, `tenant_id`, `conversation_id`, `role` (`user`\|`assistant`\|`system_event`), `content` (masked from M6), `citations jsonb` (array of `{label, chunk_id, document_id, title}`), `latency_ms`, `created_at` | The display/audit copy of the chat. The graph's own copy lives in checkpoints (§4.4). M3: FK `(tenant_id, conversation_id) → conversations ON DELETE CASCADE`; the user message is saved before retrieval, the assistant message only when the turn completes (the answer, or the abstain text if the citation check failed) |
| `orders` | `id`, `tenant_id`, `customer_id`, `order_number` (e.g. `VO-10023`), `status` (`processing`\|`shipped`\|`delivered`\|`cancelled`\|`returned`), `placed_at`, `delivered_at`, `total_cents`, `currency` | Seeded with dates relative to seed time (§3.4) |
| `order_items` | `id`, `tenant_id`, `order_id`, `sku`, `name`, `size`, `qty`, `price_cents`, `final_sale bool` | |
| `tickets` | `id`, `tenant_id`, `conversation_id`, `customer_id`, `category` (`complaint`\|`human_request`\|`refund_request`), `summary` (at most 500 characters), `transcript` (built server-side from graph state; masked from M6), `status` (`open`\|`closed`) | Migration `0005`. Created by `escalate` (complaint, or a request for a person) and, in phase B, by `refund_fallback`. Unique on `(tenant_id, conversation_id, category)`, so a node that re-runs or a repeated complaint files one ticket |
| `refunds` | `id`, `tenant_id`, `conversation_id`, `order_id`, `customer_id`, `amount_cents`, `currency`, `reason` (at most 500 characters), `status` (`requested`\|`approved`\|`rejected`\|`executed`), `mock bool = true` (a check keeps it true), `created_at`, `updated_at`, `executed_at` | Migration `0006`. Never touches money: `executed` only flips a flag and writes a log line, and only `refunds/service.py::execute_mock_refund` writes it. A partial unique index `uq_refunds_one_open (tenant_id, order_id)` over `requested`, `approved` and `executed` allows one open refund per order (ADR-0027) |
| `approvals` | `id`, `tenant_id`, `conversation_id`, `refund_id`, `status` (`pending`\|`approved`\|`rejected`), `policy_result jsonb`, `prior_status` (`active`\|`escalated`: what the conversation returns to), `decided_by`, `decided_at`, `decision_reason` (at most 500 characters), `completed_at`, `outcome_message_id`, `created_at` | Migration `0006`. The audit record. Unique on `refund_id`. Resume reads `conversation_id` from here. `completed_at` and `outcome_message_id` are set together, once, when the customer has been told the outcome; the admin queue lists rows where `completed_at IS NULL` |
| `tool_calls` | `id`, `tenant_id`, `conversation_id`, `tool_name`, `args` (masked from M6), `result_summary` (at most 500 characters; an exception is logged as its class name only), `status` (`ok`\|`error`\|`refused`), `latency_ms`, `created_at` | Migration `0005`. Dashboard tool-call log. `tool_name` is one of `lookup_order`, `list_orders`, `create_ticket`, `request_refund`, `execute_mock_refund`; injected `tenant_id`/`customer_id` arguments are dropped and noted in `result_summary` |

**Supporting tables (from the ADRs):**

| Table | Purpose | ADR |
|---|---|---|
| `jobs` | `type` (`ingest_document`), `tenant_id`, `document_id`, `status` (`queued`\|`processing`\|`done`\|`failed`), `attempts`, `max_attempts`, `locked_by`, `lease_expires_at`, `run_after`, `last_error`, `created_at`, `updated_at` | 0006. One active job per document (partial unique index). No `heartbeat_at` (ADR-0006 revised); other job types add a `payload` when they arrive |
| `rate_counters` | PK `(scope, key, window_start)` → `count` / `tokens_reserved` / `tokens_used`, `updated_at`. Scopes in M3: `llm_model_day` (key `provider:model`), `chat_ip_hour`, `chat_ip_day`, `login_ip` (keyed IP hashes), `login_account` (keyed hash of slug and email), and from spec 06 `conversation_poll_ip_minute` (history reads, so polling never uses the chat allowance). Checks keep every number `>= 0`, so a double release fails loudly. No `tenant_id` and no RLS: keys hold no tenant data. One atomic upsert (`ON CONFLICT DO UPDATE ... WHERE` under the limit) does every increment; the demo cleanup prunes windows older than two days | 0018 |
| `llm_calls` | `tenant_id`, `conversation_id` (`ON DELETE SET NULL` on that column only), `role` (`answer`, `classifier`, `order_agent`, `collect_details`; widened in `0005`), `provider`, `model`, `prompt_tokens`, `completion_tokens`, `usage_reported` (false when the provider sent no usage and the estimate was kept), `latency_ms`, `fallback_used`, `status` (`ok`\|`error`\|`refused`), `created_at` | 0019. Forced RLS. One row per answer call, written by `LlmCallTracker`; cost is computed in M7 from tokens × configured price instead of a stored `cost_estimate` |
| `guard_events` | `tenant_id`, `conversation_id`/`document_id`, `kind` (`injection`\|`pii`\|`output_leak`\|`rate_limit`), `detector`, `score`, `action` (`blocked`\|`flagged`\|`quarantined`) | 0015–0018 |
| `answer_checks` | `tenant_id`, `message_id`, `citation_check_passed`, `abstained` (said "I don't know") | Feeds the M7 quality tiles |
| `eval_runs` | `git_sha`, `run_at`, `suite`, `metrics jsonb` | Not tenant-scoped; loaded from `docs/eval/results/*.json` for the dashboard |
| LangGraph `checkpoints`, `checkpoint_writes`, `checkpoint_blobs` | Library-owned graph state | 0011. **No `tenant_id`, outside RLS.** Protected only by the ownership guard (§4.2) |

## 3. LangGraph conversation graph

### 3.1 Graph

```mermaid
flowchart TD
    START([user message]) --> IG[input_guard]
    IG -->|blocked| OG
    IG --> CI[classify_intent]
    CI -->|question| RAG[rag_answer: retrieve, rerank, answer, citation check]
    CI -->|order| OA[order_agent: ToolNode loop, lookup/list orders]
    CI -->|refund| CD[collect_details]
    CI -->|complaint / human| ESC[escalate: create ticket with transcript]
    CI -->|other| FR[fixed_reply: fixed message, no ticket]
    CD -->|details missing: ask customer| OG
    CD --> RP[check_refund_policy: plain Python rules]
    RP -->|not eligible| OG
    RP -->|eligible| AG[approval_gate: interrupt]
    AG -->|admin approves, Command resume| EX[execute_mock_refund: re-reads approval row]
    AG -->|admin rejects| OG
    EX --> NO[notify_outcome]
    NO --> OG
    RAG -->|no grounded answer, customer accepts human| ESC
    RAG --> OG
    OA --> OG
    FR --> OG
    ESC --> OG
    OG[output_guard] --> END([stream to client])
```

**Build phases (spec 06).** The diagram is the target. It is built in phases, and `graph/builder.py` (`build_graph(phase)`) wires only what exists:

- **Phase A (built):** `START → rag_answer → END`. The M3 answer logic moved into a node without changes (`chat/handler.py: answer_from_documents`). No `input_guard` or `output_guard` yet: they arrive with M6, and the nodes that save a reply already return their text so the guards can wrap them later.
- **Phase B (built):** `classify_intent` and its routes, the order tools (`order_agent` ⇄ `order_tools`), `escalate`, and `fixed_reply` for the `other` intent. A `human` intent (the customer asks for a person, or says yes to the human offer) routes to `escalate` like `complaint`. The refund route goes to `refund_fallback`, which files a `refund_request` ticket and leaves the status alone, until phase C. Still no `input_guard` or `output_guard` (M6): every node that speaks returns its text, so the guards can wrap them later. A classifier that cannot run ends the turn with `error {unavailable}`; it never falls through to `rag_answer`.
- **Phase C (built):** the refund path: `collect_details` (asks for a missing order number or reason, keeping the `refund` intent while `pending_action` is set), `refund_policy` (plain Python rules, then `request_refund`), `approval_gate` (`interrupt`), `execute_mock_refund` and `notify_outcome`. `refund_fallback` is no longer wired in this phase. A refund request that is saved ends the customer's turn with `awaiting_approval` and then `done`; the admin's decision resumes the same thread.

All phases are run by `graph/runner.py` (ADR-0026), the only module that touches the checkpointer.

Same as ADR-0011, plus one explicit edge: `collect_details` can end the turn to ask the customer for a missing field (order number, reason). The next user message re-enters the graph and the classifier keeps the `refund` intent while `pending_action` is set.

### 3.2 State

```python
class ConversationState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    tenant_id: UUID            # from Principal at turn start; never from the LLM
    customer_id: UUID          # from Principal at turn start; never from the LLM
    intent: Literal["question", "order", "refund", "complaint", "human", "other"] | None
    human_offered: bool        # the last answer offered a person, so "yes" classifies as human
    agent_messages: list[AnyMessage]  # this turn's tool exchange; overwritten each turn
    reply: Reply | None        # what the last node said; reset each turn; the runner builds `done` from it
    retrieved: list[RetrievedChunk]   # chunk_id, document_id, score, rank
    citations: list[UUID]             # chunk IDs the answer cites
    pending_action: RefundDraft | None  # order_number, items, reason, amount
    approval_id: UUID | None
    guard: GuardResult | None         # input/output guard verdicts for routing
```

| Field | Written by | Read by |
|---|---|---|
| `messages` | runner (user turn), every answering node | all LLM nodes |
| `tenant_id`, `customer_id` | runner, from the verified `OwnedConversation` | tools (injected), retrieval |
| `intent` | `classify_intent` (`with_structured_output`, `json_schema`) | router edges |
| `human_offered` | every answering node (`rag_answer` sets it when it abstains) | `classify_intent` (a prompt hint) |
| `agent_messages` | runner (reset), `order_agent`, `order_tools` | `order_agent` |
| `reply` | every node that ends the turn | the runner (`done`, or no `done` after an error) |
| `retrieved`, `citations` | `rag_answer` | `output_guard` (citation check), SSE `citation` events |
| `pending_action` | `collect_details`, `check_refund_policy` | `approval_gate`, `execute_mock_refund` |
| `approval_id` | `request_refund` tool inside `check_refund_policy` path | `approval_gate`, `execute_mock_refund` |
| `guard` | `input_guard`, `output_guard` | edges |

### 3.3 Nodes

| Node | Does | Side effects | Idempotency on resume |
|---|---|---|---|
| `input_guard` | Rate-limit check, Prompt Guard 2 on the user message (512-token windows), PII detection | `guard_events` row if flagged | Re-running is harmless (read-only except the event row, which is keyed by message ID) |
| `classify_intent` | Structured output → `intent`. Keeps `refund` while `pending_action` is set | `llm_calls` row | — |
| `rag_answer` | `hybrid_search` → rerank → grounded answer with fenced `<context>` → citation-ID check. If no chunk passes the threshold or the check fails: "I don't know" + offer a human | `llm_calls`, `answer_checks` | — |
| `order_agent` ⇄ `order_tools` | The agent chooses a tool and business arguments; `order_tools` is a hand-written executor (not `ToolNode`) that builds the scope from state and calls `run_tool`. At most 3 tool calls per round; the turn's 4th model call is the last (`CallCounter`) | `tool_calls` rows, `tool_call` events | — |
| `fixed_reply` | Greetings and thanks get one fixed message: no ticket, no tool, status unchanged | assistant `messages` row | — |
| `collect_details` | Extracts `RefundDraft` (order number, reason) from the conversation (structured output); asks for what is missing and ends the turn | `llm_calls` row | Pure |
| `refund_policy` (`check_refund_policy` in the diagram) | Loads the order by tenant, customer and number, runs the plain Python rules (§3.4); if eligible, calls `request_refund`, which in one transaction inserts `refunds(requested)` and `approvals(pending)`, sets the conversation `awaiting_approval` and logs the call. Every ending clears `pending_action` | DB rows, `tool_calls` row, one assistant message | **Re-entry check before the policy:** this conversation's own refund for the order whose approval is not completed means a replay, so the node writes nothing and goes on to the gate. The insert is `ON CONFLICT DO NOTHING` on the open-refund index (ADR-0027) |
| `approval_gate` | Only `interrupt({"approval_id": ...})`, then a re-read of the approval row. The runner sends the SSE `awaiting_approval` event | — | The only interrupt point. The resume payload is only a wake-up: it carries the approval id and **no decision**. The nodes read the decision from the approval row |
| `execute_mock_refund` | Re-reads `approvals` under RLS; refuses unless `status = approved` and `decided_by` is set; flips `refunds.status = executed`, `mock = true` and writes its `tool_calls` row in the same transaction | DB update, `tool_calls` row | `UPDATE … WHERE status = 'approved'` (a second run updates 0 rows and writes nothing) |
| `notify_outcome` | Saves the fixed approved/rejected message (no LLM), sets `approvals.completed_at` and puts the conversation back to its `prior_status` | message, status | `UPDATE … WHERE completed_at IS NULL RETURNING`: only the run that gets a row saves the message |
| `escalate` | Files one ticket with a transcript built from state, logs a `create_ticket` tool call, sets status `escalated` and saves the reply, in one transaction | `tickets`, `tool_calls`, `messages` rows | Keyed on `(conversation_id, category)`; a repeat returns the existing ticket and notes it |
| `refund_fallback` | Phase B only: a `refund_request` ticket, status unchanged | same, without the status change | same key |
| `output_guard` | Citation IDs ⊆ retrieved IDs; leak scan (other tenant IDs, system prompt markers, unmasked PII); tool-arg Pydantic validation already happened in the tools | `guard_events` | Pure |

**Interrupt and resume:**
1. Admin calls `POST /admin/approvals/{id}/decision` with `approve|reject` and a reason.
2. The endpoint resolves the admin's scope (§4.3), loads the approval under RLS (missing, another tenant's or out of scope is 404), then calls `load_owned_conversation(principal, approval.conversation_id)`.
3. It commits the decision (`decided_by`, `decided_at`) **first**, in its own transaction. That row is the audit record and the thing `execute_mock_refund` trusts. A repeat of the same decision retries; the opposite one is 409.
4. It takes the conversation lock (409 `resume_in_progress` if held) and calls `runner.resume`, with `thread_id = approval.conversation_id` from the row, never from the request body. The wake-up `Command(resume={"approval_id": ...})` carries no decision. If the turn died earlier, `resume` first finishes the dangling refund step.
5. The customer sees the outcome the next time their chat page polls `GET /conversations/{id}` while `awaiting_approval`.

**Tools.** All tools take only business arguments (order number, reason, summary). `tenant_id` and `customer_id` are never model arguments: the runner writes them into state from the `OwnedConversation`, `order_tools` builds a `CustomerScope` from state, and `run_tool` drops those two keys if a model passes them anyway (noting it in `tool_calls.result_summary`). There is **no** tool that executes a refund.

| Tool | Args from the LLM | Scope enforced in code |
|---|---|---|
| `lookup_order` | `order_number` | `WHERE tenant_id = state.tenant_id AND customer_id = state.customer_id`; not found → "no order with that number on your account" |
| `list_orders` | `status?`, `limit?` | same |
| `create_ticket` | `category`, `summary` | transcript built server-side from `messages` |
| `request_refund` | none: **code, not an LLM tool.** `refund_policy` calls it with the order and reason `collect_details` extracted | only creates `requested` + `pending` rows, after the policy passed |
| `escalate` | `reason` | creates ticket, sets status |

### 3.4 Refund policy (demo data, author can change)

`check_refund_policy(order, draft, now: datetime)` is a pure function with an **injectable clock** (`now` is a parameter; production passes `clock.now()`, tests and evals pass a frozen date). Eligible only if all hold:

1. `order.status == "delivered"`
2. `now - order.delivered_at <= 30 days`
3. No requested item is `final_sale`
4. `draft.amount <= order.total_cents` (defaults to the item prices)
5. no `requested`, `approved` or `executed` refund exists for the order in any conversation, except this conversation's own `requested` refund (replay)

Every eligible refund still waits for an admin (auto-approving small refunds is a nice-to-have). The result (each rule, pass/fail) is stored in `approvals.policy_result` so the admin sees why it was eligible.

**Seed data is relative to seed time.** The seeder computes `placed_at` / `delivered_at` as offsets from `now()` at seed time (e.g. "delivered 5 days ago", "delivered 45 days ago"), so the demo always has both eligible and ineligible orders. Eval scenarios use a **frozen date** and fixed fixtures so their expected outcomes never drift.

## 4. Tenant-isolation strategy

### 4.1 Layers (defence in depth)

| # | Layer | What it stops |
|---|---|---|
| 1 | **Principal from the JWT** (`tenant_id`, `user_id`, `role`). Nothing tenant-related is read from the request body | Forged tenant IDs |
| 2 | **`SET LOCAL app.tenant_id`** at the start of every request transaction and every job transaction | Queries running without a tenant context (RLS returns zero rows) |
| 3 | **Repository filters**: every query filters by `tenant_id`; customer-scoped queries (orders, conversations, refunds) also filter by `customer_id` | Mistakes in one layer |
| 4 | **RLS, `FORCE`d, app connects as a non-owner role** | A missing filter in application code |
| 5 | **Tools get IDs from graph state**, never from LLM arguments | Prompt injection asking for "order VO-1 of tenant B" |
| 6 | **Retrieval** runs under RLS and with an explicit `tenant_id` predicate; quarantined chunks excluded | Cross-tenant citations |

### 4.2 The checkpoint gap and the ownership guard

LangGraph's checkpoint tables have no `tenant_id`, so layers 2–4 don't protect them. `load_owned_conversation(principal, conversation_id) -> OwnedConversation` is the single gate:

- customer: `tenant_id = principal.tenant_id AND customer_id = principal.user_id`
- admin: `tenant_id = principal.tenant_id AND role = admin`
- otherwise **404** (same response for "doesn't exist" and "not yours")

The graph runner's functions accept only `OwnedConversation`. A lint/test rule fails if anything outside `graph/runner.py` imports the checkpointer. Approve/reject resumes with the approval row's `conversation_id`. Checkpoint pruning runs per tenant through the same guard.

### 4.3 Public demo isolation (ephemeral demo customers)

- **One-click "Try as customer"** creates a fresh `users` row in Veloura (`role = customer`, `is_demo = true`, `expires_at = now() + 24h`) and **copies the sample order set** to that user, with dates relative to now. It then issues the JWT. Visitors therefore never share orders, conversations, refunds or tickets.
- **One-click "Try as admin"** logs into a demo admin for Veloura with `can_upload = false`. Upload routes check this flag in code and return 403. The demo admin is shared, so its **scope** is one customer: when the button is pressed from a demo customer's session, the admin token carries `demo_customer_id` and the approvals queue and decisions cover only that customer's refunds. Without a customer session the scope is empty (every decision is 404); a claim for a customer who is gone or expired is a 401; a real admin sees the whole tenant (ADR-0012, "Demo-admin scope"). "Back to my chat" reissues the customer session. Visitor messages are PII-masked from M6.
- **TTL cleanup:** a periodic job deletes expired demo users and everything they own (conversations, checkpoints via the guard, messages, orders, refunds, approvals, tickets, tool calls).
- **Limits:** per-IP cap on demo-user creation per hour (counted on `users.ip_hash`), plus the per-user token budget (ADR-0018).

### 4.4 Where raw vs masked text lives

| Store | Text | From |
|---|---|---|
| LangGraph checkpoints (`messages` in state) | **Raw** (the model needs the real order number, size, etc. to act) | always |
| `messages` table | Masked | M6 |
| `tool_calls.args`, `guard_events`, app logs | Masked | M6 |
| Langfuse traces | Masked | M6 (before M6: dev and eval runs only, on fictional data, no production tracing) |
| `tickets.transcript` | Masked | M6 |
| Prompt Guard requests (third party) | Masked first | M6 |
| `chunks.text` | As uploaded (tenant documents, not customer PII) | always |

Because checkpoints hold raw text, they are the most sensitive store: they're reachable only through the ownership guard, pruned to the latest few per thread, and deleted with expired demo users.

### 4.5 Isolation tests (written first, M1/M4)

- Every repository function, endpoint, retriever and tool returns zero cross-tenant rows with two seeded tenants.
- Raw SQL as the app role with tenant A set cannot read tenant B rows.
- Every table with `tenant_id` has RLS enabled and forced.
- Graph state (ADR-0013): cross-tenant and cross-customer history reads → 404; cross-tenant resume → 404, checkpoint unchanged, approval still `pending`; cross-customer stream → 404, no new checkpoint; forged thread ID in approve body ignored; route-coverage test for the guard.
- Demo: two ephemeral demo customers can't see each other's orders, conversations or refunds; demo admin upload → 403; expired demo user's rows (and checkpoints) are gone after cleanup.

## 5. Request flows for the 7 core user flows

### Flow 1: Admin sets up the knowledge base

As built in M2 (spec 03). The injection scan, `progress` and quarantine arrive with M6; URL ingestion is deferred.

```mermaid
sequenceDiagram
    actor A as Admin
    participant API
    participant DB as Neon
    participant W as Worker
    A->>API: POST /documents (Markdown or PDF file, CSRF header)
    API->>API: body limit, upload-admin guard, size, empty, type check
    API->>DB: one tx: insert documents(queued, bytes) + jobs(queued)
    API-->>A: 202 {id, title, status: queued}
    API->>W: wake()
    W->>DB: expire old leases (re-queue with backoff, or fail)
    W->>DB: claim job (SKIP LOCKED, lease); documents.status = processing
    W->>W: in a thread: parse (pypdf / Markdown) → split → embed (fastembed, bge-small)
    W->>DB: one fenced tx: job done (WHERE locked_by = me); delete old chunks + insert new; documents.status = indexed, bytes cleared
    A->>API: GET /documents (polls every 3 s while queued or processing)
    API-->>A: statuses, errors, chunk counts
```

Failure path: a document problem (broken, encrypted or text-less PDF, over a cap, model mismatch) → `failed` at once with a fixed message. Any other error → back to `queued` with backoff until `max_attempts`, then `failed` with "Indexing failed after N attempts". A worker that dies leaves an expired lease, which the next poll re-queues or fails. A worker that lost its lease writes nothing.

### Flow 2: Customer asks a policy question

As built in M3: a linear handler (`chat/handler.py`'s `answer_turn`), no graph yet. M4 moves these steps into graph nodes (`classify_intent` → `rag_answer` → `output_guard`); M6 adds the input guard.

```mermaid
sequenceDiagram
    actor C as Customer (SPA)
    participant API as POST /chat/{id}/messages
    participant DB as Postgres (app role)
    participant H as answer_turn
    participant R as ChunkRetriever
    participant L as Chain (BudgetedModel × 4)
    C->>API: {content}, X-CSRF-Token
    API->>DB: load_owned_conversation (404), status active (409)
    API->>DB: count_chat_message (429 + Retry-After)
    API->>DB: chain_has_room (429 budget_exhausted)
    API->>API: GROQ_API_KEY set (503)
    API-->>C: 200 text/event-stream
    API->>H: answer_turn(owned, content)
    H->>DB: recent_messages(4), add_message(user)
    H->>R: retrieve(content): vector top-20 + FTS top-20, RRF, rerank 20 → 5
    alt no chunks or top score below threshold
        H->>DB: save abstain text
        H-->>C: token(abstain text), suggestions(human_offer), done(abstained)
    else answer
        H->>L: astream(prompt): reserve in a pool, fall through full or failing models
        L-->>C: token, token, ... (as they arrive)
        H->>H: check_citations: every [n] in the turn's labels, at least one
        H->>DB: save answer (or abstain text), touch conversation
        H-->>C: citation... or one replace; suggestions; done
    end
```

If retrieval scores are below the threshold or the citation check fails, the answer is "I couldn't find this in Veloura Outfitters's documents. Would you like me to connect you with a person?" with a "Talk to a person" button that shows the tenant's `support_contact` (no request is sent; M4 rewires it to `escalate`). A client disconnect cancels the turn; the handler's shielded cleanup releases any unsettled reservation, and no assistant message is saved.

### Flow 3: Customer asks about their order

1. `input_guard` → `classify_intent` = `order`.
2. `order_agent` calls `lookup_order(order_number="VO-10023")`. `tenant_id` and `customer_id` are injected from state.
3. The tool queries under RLS with both filters. Another customer's order number returns "not found on your account", identical to a nonexistent one.
4. `tool_calls` row written; SSE `tool_call` event shows "Looked up order VO-10023".
5. The LLM phrases the status; `output_guard` scans for other-tenant identifiers.

### Flow 4: Customer requests a refund (human in the loop)

```mermaid
sequenceDiagram
    actor C as Customer
    actor A as Admin
    participant API
    participant G as Graph runner
    participant DB as Neon
    C->>API: "I want a refund for VO-10023, wrong size"
    API->>G: run (owned conversation)
    G->>G: classify_intent → refund; collect_details
    G->>G: check_refund_policy(order, draft, now) → eligible
    G->>DB: upsert refunds(requested) + approvals(pending)
    G->>G: approval_gate: interrupt()
    G-->>C: awaiting_approval event ("an agent will review this")
    A->>API: GET /admin/approvals
    A->>API: POST /admin/approvals/{id}/decision (approve, reason)
    API->>DB: load approval (RLS, pending) → load_owned_conversation
    API->>DB: write decision (decided_by, decided_at)
    API->>G: Command(resume=decision), thread_id = approval.conversation_id
    G->>DB: execute_mock_refund: re-read approval; approved? flip refunds → executed
    G->>G: notify_outcome → output_guard
    G-->>C: outcome message (seen on next poll / stream)
```

Ineligible: the customer is told which rule failed and offered a human. Rejected: `notify_outcome` explains, no refund row changes beyond `rejected`. Every step writes `tool_calls` / `approvals` / `messages`.

### Flow 5: Complaint or hard case

1. `classify_intent` = `complaint` (or `other` with low confidence, or the customer asks for a person).
2. `escalate` builds the transcript server-side from `messages` (masked from M6) and calls `create_ticket(category, summary)`.
3. Conversation status → `escalated`; the customer gets the ticket number; the ticket appears in the admin dashboard.

### Flow 6: Admin monitors

All reads come from our own tables under RLS, never from Langfuse:

| Panel | Source |
|---|---|
| Conversations (list + transcript) | `conversations`, `messages` (transcript view goes through the ownership guard) |
| Tool-call log ("Agent activity") | `tool_calls`, through `GET /admin/activity`: the latest 50 calls, newest first, with the same admin scope as the approvals queue (tenant, one demo customer, or none). A row shows only the order number from `args`, never the rest |
| Pending approvals | `approvals` + `refunds` + `policy_result`, through `GET /admin/approvals` |
| Cost and response time | `llm_calls` (tokens × configured price, p50/p95 latency), `messages.latency_ms` |
| Quality scores | latest `eval_runs`, citation-check pass rate and "I don't know" rate from `answer_checks` |

### Flow 7: Quality is measured

1. A PR triggers CI: lint, types, unit, integration, isolation tests, then `eval/run.py --suite deterministic`.
2. The runner seeds a fresh eval tenant from fixtures with a frozen clock, runs retrieval, action and attack datasets (fake LLM where the metric allows), and computes metrics.
3. Metrics are compared with thresholds in `eval/thresholds.toml`; any gate failing fails the PR.
4. On manual dispatch, `--suite llm` runs live-model scenarios and Ragas (judge on Gemini, cached, optional subset).
5. Results go to `docs/eval/results/<date>-<sha>.json`; a script rewrites the README table. Details: `docs/03-eval-plan.md`.

## 6. Streaming events (SSE)

`token`, `citation`, `replace`, `intent`, `tool_call`, `awaiting_approval`, `suggestions`, `error`, `done` (ADR-0014). M3 sends `token`, `citation`, `replace`, `suggestions`, `done` and `error`, in the order tokens → (citations | one `replace`) → `suggestions` → `done`, or a single `error` with a fixed message and no `done`. From M4 the stream is driven by `graph.astream(stream_mode=["custom", "updates"])`: nodes write their events with the stream writer (`custom`), and the runner reads the node's `reply` from `updates` to build `done`. `rag_answer` streams its tokens; the order summary, `fixed_reply`, `escalate` and the cap message arrive as one `token` each; classifier tokens are never streamed. `tool_call {name, status}` is sent after each tool (no arguments or results). `intent {intent}` is sent once, by the runner, when `classify_intent` returns an intent (a failed classification sends none); the SPA shows it with the tool steps above the answer. `GET /conversations/{id}` returns the same steps per assistant message (`steps: [{name, status}]`, each tool call going to the first message saved at or after it, and dropped if that message is the customer's, as after a failed turn), so they survive a reload; arguments, result summaries and latency never leave the server. `error` has a fourth code, `unavailable` (the classifier could not run), with fixed text and no `done`. `awaiting_approval` (no payload) is sent by the runner when a turn ends at the approval gate, just before `done`; the SPA then stops sending and polls the conversation until the outcome message arrives.

**Streaming vs output guard.** Tokens are streamed before `output_guard` runs. The citation check runs once the answer is complete (revised 2026-12-22, spec 04 Q1): if it fails, the client receives one `replace` event whose text swaps the streamed answer for the "I don't know" message, and only that text is saved. While the stream is open the SPA shows a live step status ("Reading your message...", then "Searching the policies...", "Checking your orders..." or "Working on it..."), and citation chips appear only after `done`. This is a known tradeoff (latency vs a brief flash of an unverified answer); buffering the full answer is the fallback if evals show frequent replacements.

## 7. Constraint risks

| Risk | Where | Mitigation |
|---|---|---|
| **⚠ Container RAM** with LangGraph, Presidio + spaCy, two ONNX models and the in-process worker | API container | M0b measured it (it didn't fit Render's 512 MiB, ADR-0023). The Azure VM's `app` container is capped at 2 GiB with no swap, the same limit the CI gating smoke enforces (reranker on); real-traffic memory is recorded in ADR-0025 |
| **⚠ Groq token limits** (e.g. 200K TPD on one model): **an estimate of ~30-35 turns/day per model**, from ~3K tokens/call × 2 calls/turn. To be measured in M3 from `llm_calls` | Chat, evals | Token budget per call, 80% headroom, Gemini fallback, per-environment keys, cached eval responses |
| **⚠ Prompt Guard 30 RPM** | Ingestion, chat | Token bucket with chat priority; heuristic fallback at chat time; slow ingestion is acceptable |
| **⚠ Neon 1 GB** | Checkpoints, vectors | Prune checkpoints to latest N per thread; delete expired demo users; 384-dim vectors |
| **⚠ Neon cold start** (scale to zero after 5 min) | First request | Waking banner; health check warms DB |
| **⚠ Langfuse 50k units/month** | Traces | Dev/eval only until M6, then sampled production traces |
| **⚠ Laptop CPU** (15 W i5) | Embedding, eval runs | Cap onnxruntime threads at 4; small corpus; no Docker Desktop (images built only in CI) |
| psycopg async on Windows | Dev | Selector event loop; smoke test in M0a |
