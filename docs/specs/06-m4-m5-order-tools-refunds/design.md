# Design 06: LangGraph router, order tools and refund approval

- **Spec:** [spec.md](spec.md)
- **Status:** Approved
- **Date:** 2026-12-26

## Summary
The chat route stops calling `answer_turn` directly and hands the turn to a **graph runner** (`supportops/graph/runner.py`). The runner is the only module that touches the LangGraph checkpointer, and it accepts only an `OwnedConversation`. It runs an explicit `StateGraph` whose nodes are thin wrappers around plain code: the M3 answer logic (moved, not rewritten), a structured-output classifier, a two-node order loop with our own tool executor, an escalation node, and a refund path. The refund path is policy in pure Python, then one database transaction, then `interrupt()`, then an execute node that trusts only the approval row, then a templated outcome. Every safety rule sits in code at one point: ownership guard before the runner, scope from graph state in the tool executor, policy before the insert, a partial unique index, an atomic decision `UPDATE`, and a session advisory lock per conversation. This is the simplest design that meets the spec: no new services or dependencies, and one Postgres for state, locks and audit rows. Each phase (A to D) adds nodes and edges to the same builder.

## Components and files
| Component | Responsibility | Files (new or changed) | Requirements |
| --- | --- | --- | --- |
| Graph state and builder | `ConversationState` TypedDict, `TurnContext` (runtime dependencies, never checkpointed), and `build_graph()` wiring nodes and conditional edges per phase | new `graph/__init__.py`, `graph/state.py`, `graph/context.py`, `graph/builder.py` | R3, R6, R12, R22 |
| Graph runner (sole checkpointer owner) | Opens the `AsyncConnectionPool`, compiles the graph with `AsyncPostgresSaver`, runs a turn, resumes, reports "finished", deletes threads for cleanup, runs the owner-role setup step | new `graph/runner.py`, `graph/setup.py` (CLI) | R1, R2, R4, R5, R26, R32 |
| Classifier node | Structured-output intent with `human_offered` and `pending_action` hints; writes `conversations.intent_last` | new `graph/nodes/classify.py` | R6, R12, R22 |
| RAG node | Wraps the M3 answer logic. Gets history from state, forwards M3 events, records the reply and `human_offered` | new `graph/nodes/rag.py`; changed `chat/handler.py` (extract `answer_from_documents`, keep `answer_turn` as a wrapper), `chat/prompt.py` (history as a role/content protocol) | R3, R4 |
| Order loop | `order_agent` (LLM with `bind_tools`) and `order_tools` (our executor: validate business arguments, drop injected IDs, inject scope from state, log, emit event) | new `graph/nodes/orders.py`, `graph/tools.py`; changed `db/repositories/orders.py` (`get_order_by_number`, `list_orders` filters) | R7, R8, R11, R12 |
| Escalation and fixed replies | `escalate` (idempotent ticket, transcript from state, status `escalated`, one `create_ticket` `tool_calls` row and `tool_call` event per call), `fixed_reply` (`other`), the cap message, the phase-B refund fallback | new `graph/nodes/escalate.py`, `graph/nodes/replies.py`, `db/repositories/tickets.py` | R6, R9, R10, R12 |
| Refund domain (plain code) | Pure policy and amount; the `request_refund` transaction; `execute_mock_refund`; outcome completion; fixed templates | new `refunds/__init__.py`, `refunds/policy.py`, `refunds/service.py`, `refunds/templates.py`, `db/repositories/refunds.py`, `db/repositories/approvals.py` | R17, R18, R19, R20, R21, R25, R27, R28 |
| Refund nodes | `collect_details`, `refund_policy`, `approval_gate` (`interrupt()` only), `execute_mock_refund`, `notify_outcome` | new `graph/nodes/refund.py` | R20, R21, R22, R25, R27 |
| Tool-call log | One `tool_calls` row per tool invocation; status mapping | new `db/repositories/tool_calls.py` | R11, R28 |
| Non-streaming LLM path | `BudgetedModel.ainvoke` over any `Runnable`, `invoke_model()` (twin of `stream_answer`), role chains for classifier, agent and details | changed `llm/budgeted.py`, `llm/factory.py`, `chat/services.py` | R12, R13 |
| SSE events | `tool_call {name, status}`, `awaiting_approval {}`, error code `unavailable` | changed `chat/events.py` | R11, R12, R20 |
| Chat routes | Runner instead of handler; 409 on `awaiting_approval`, `closed` and busy; `escalated` accepted; `GET /conversations` and `GET /conversations/{id}` with their own poll limit | changed `api/chat.py`, `db/repositories/conversations.py`, `db/repositories/messages.py` | R10, R14, R23, R26, R34 |
| Conversation lock | `pg_try_advisory_lock` on a connection from a separate `NullPool` lock engine (direct host); idempotent, shielded release | new `chat/lock.py`; changed `main.py` (build and dispose the lock engine) | R26 |
| Approvals API and decisions | Queue listing, the decision service (atomic write, then lock, then resume, then retry semantics) | new `api/approvals.py`, `refunds/decisions.py` | R24, R26, R29, R33 |
| Demo-admin scope | `demo_customer_id` claim, scope dependency, "Try as admin" with claim, "Back to my chat" | changed `auth/tokens.py`, `api/demo.py`, `api/auth.py` (`UserInfo.can_return_to_customer`); new `auth/scope.py` | R30, R31 |
| Schema | Phase B and phase C migrations and models | new `migrations/versions/20261226_0005_tickets_tool_calls.py`, `20261227_0006_refunds_approvals.py`; changed `db/models.py` | R13, R16, R19 |
| Rate limits | `conversation_poll_ip_minute` scope and `count_conversation_poll()` | changed `ratelimit/counters.py`, `ratelimit/limits.py` | R34 |
| Demo cleanup | Checkpoints first (through `delete_threads`), then users | changed `demo/cleanup.py`, `db/repositories/users.py` (`expired_demo_conversation_ids`), `main.py` | R32 |
| App wiring and config | Runner opened in the lifespan, `create_app(graph_runner=...)` for tests, new settings and env examples, deploy key check, and the CI image smokes run with the runner open (`python -m supportops.graph.setup` on the service database, then `CHECKPOINT_DATABASE_URL` set for the 2g and 512m smokes), so startup and RAM are measured with the pool and the compiled graph | changed `main.py`, `config.py`, `.env.example`, `deploy/app.env.example`, `deploy/deploy.sh` (required key), `.github/workflows/ci.yml` (image job) | R5 |
| SPA | Bold rendering, awaiting-review state and polling, reload and reopen, approvals queue with Retry, "Review as admin" and "Back to my chat" | changed `frontend/src/api/chat.ts`, `api/auth.ts`, `pages/ChatPage.tsx`, `pages/AdminPage.tsx`, `components/chat/MessageBubble.tsx`; new `lib/bold.tsx`, `hooks/useConversationPoll.ts`, `api/approvals.ts`, `components/admin/ApprovalsQueue.tsx` | R15, R31, R33, R34, R35 |
| Eval | Action scenarios, a scripted-LLM scenario runner with a frozen clock, and new metrics | new `eval/datasets/actions.jsonl`, `eval/actions.py`; changed `eval/deterministic.py`, `eval/metrics.py`, `eval/run.py` | R36, R37 |
| Test support | Checkpoint setup in `migrated`, `CHECKPOINT_DATABASE_URL` mapped to the test app URL, a `graph_runner` fixture, a default fake classifier, truncation of the new tables | changed `backend/tests/conftest.py`, `backend/tests/support/chat.py`, `backend/tests/support/tenants.py`; new `backend/tests/support/graph.py` | all |
| Docs | Runbook "Migrations before merge" (migrations, `setup()`, `CHECKPOINT_DATABASE_URL` in the VM `app.env`, `deploy.sh` copied to the VM and checked with `sha256sum`, all before the merge). Architecture: §2 rows for `tickets` (`category` `complaint`/`human_request`/`refund_request`), `refunds` (`conversation_id`, `currency`, `updated_at`), `approvals` (`prior_status`, `completed_at`, `outcome_message_id`) and `llm_calls.role`; §3.1 graph (no `input_guard`/`output_guard` until M6, the `human` intent, `fixed_reply`, `refund_fallback`); §3.2 state fields; §3.3 nodes and tools (`order_tools` executor instead of `ToolNode`/`InjectedState`, `request_refund` is code and not an LLM tool, the resume payload is only a wake-up); §3.4 rule 5; §4.3 demo-admin scope; §6 SSE events. All are checked in the `/validate` docs diff for AC26. Also the resume map, eval plan, two ADRs, README commands | changed `docs/runbook-azure-vm.md`, `docs/01-architecture.md`, `docs/04-resume-map.md`, `docs/03-eval-plan.md`, `README.md`; new `docs/adr/0026-*.md`, `docs/adr/0027-*.md` | AC26, AC33 |

All Python paths are under `backend/src/supportops/` unless they start with `backend/`, `eval/`, `frontend/`, `deploy/` or `docs/`.

**Dependencies.** No new package. `langgraph` 1.3.3, `langgraph-checkpoint` 4.4.0, `langgraph-checkpoint-postgres` 3.3.0, `langgraph-prebuilt` and `langgraph-sdk` are already in `pyproject.toml` and `uv.lock`, and they are pure-Python wheels (`py3-none-any`). Their compiled dependencies, checked in `uv.lock`: `ormsgpack` 1.13.1 and `xxhash` 4.1.0 both ship cp313 wheels for `win_amd64`, `manylinux x86_64` and `manylinux aarch64`. `psycopg-pool` 3.3.4 is pure Python. So all three targets (win_amd64, linux/amd64, linux/arm64) are covered.

## Interfaces

### Settings (`config.py`)
```python
checkpoint_database_url: SecretStr | None = None   # CHECKPOINT_DATABASE_URL: app role, direct Neon host
chat_history_messages: int = Field(default=10, ge=2, le=50)       # R4 window N
chat_max_llm_calls_per_turn: int = Field(default=4, ge=1, le=4)   # R12
conversation_polls_per_ip_per_minute: int = Field(default=60, ge=1)  # R34
```
`CHECKPOINT_DATABASE_URL` accepts `postgresql+psycopg://` or `postgresql://`. The runner converts it with `db.engine.to_libpq_url`. It is blank in `.env.example` and required by `deploy/deploy.sh`. When it is unset, the runner is `None` and chat answers 503 "Chat is not configured" (the same as a missing Groq key).

### Graph state and context (`graph/state.py`, `graph/context.py`)
```python
Intent = Literal["question", "order", "refund", "complaint", "human", "other"]

class RefundDraft(TypedDict):
    order_number: str | None
    reason: str | None                      # truncated to 500 chars in code before storing (Q3)

class Reply(TypedDict):
    message_id: str                         # messages.id of the saved assistant message
    abstained: bool
    reason: AbstainReason | None
    failed: bool                            # an error event was sent; the runner sends no `done`

class ConversationState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]  # Human + final AI only; ids = messages.id
    tenant_id: str                          # from OwnedConversation, set by the runner each turn
    customer_id: str                        # same
    intent: Intent | None
    human_offered: bool                     # set by every answering node
    pending_action: RefundDraft | None
    approval_id: str | None
    decision: Literal["approved", "rejected"] | None    # read from the approval ROW after resume
    agent_messages: list[AnyMessage]        # this turn's tool exchange; plain overwrite, reset per turn
    reply: Reply | None                     # reset per turn

@dataclass
class TurnContext:                          # passed as `context=`; never stored in checkpoints
    engine: AsyncEngine
    settings: Settings
    services: ChatServices
    clock: Callable[[], datetime]
    principal: Principal | None             # None on an admin resume
    tenant_name: str
    tenant_settings: Mapping[str, Any]
    started: float
    calls: CallCounter                      # R12: per-invocation counter

class CallCounter:
    def __init__(self, cap: int) -> None: ...
    def take(self) -> None: ...             # raises TurnCapReached when `cap` calls were taken
```
**State and the `messages` table stay in step.** Every node that saves an assistant message (`rag_answer`, `order_agent`, `escalate`, `fixed_reply`, the cap message, `collect_details`, `refund_policy`, `notify_outcome`) also returns `{"messages": [AIMessage(id=str(message_id), content=text)]}` with the same id. So history after a resume or a replay matches the display copy, and `add_messages` never duplicates a message.

Nodes get `runtime: Runtime[TurnContext]` (LangGraph `context_schema`) and send events with `runtime.stream_writer(event)`, where `event` is a `ChatEvent`. The engine, models and clock never enter graph state. ([LangGraph Graph API: runtime context](https://docs.langchain.com/oss/python/langgraph/graph-api))

### Graph (`graph/builder.py`)
```python
def build_graph(phase: Literal["A", "B", "C"] = "C") -> StateGraph[ConversationState]:
    """The uncompiled graph. Only the runner compiles it, with the checkpointer."""
```
- Phase A: `START → rag_answer → END`.
- Phase B: `START → classify_intent → {question: rag_answer, order: order_agent, refund: refund_fallback, complaint|human: escalate, other: fixed_reply}`. `order_agent ⇄ order_tools` loops while the last agent message has tool calls. Every handler then goes to `END`.
- Phase C: `refund → collect_details → {missing: END, ok: refund_policy}`, `refund_policy → {ineligible|not_found|conflict: END, eligible: approval_gate}`, `approval_gate → {approved: execute_mock_refund, rejected: notify_outcome}`, `execute_mock_refund → notify_outcome → END`.
- `phase` is a constant in the runner (`GRAPH_PHASE`) and changes with each phase commit. It is not a setting. The fallback ships with `"B"`.

### Graph runner (`graph/runner.py`), the only importer of `langgraph.checkpoint.*`
```python
POOL_MIN, POOL_MAX = 2, 4

@asynccontextmanager
async def open_graph_runner(settings: Settings) -> AsyncIterator["GraphRunner | None"]:
    """Open the checkpoint pool (autocommit, prepare_threshold=0, dict_row, check_connection,
    min 2, max 4, opened without waiting) and compile the graph. Yields None if unset."""

class GraphRunner:
    async def run_turn(self, conversation: OwnedConversation, turn: TurnInput,
                       context: TurnContext) -> AsyncIterator[ChatEvent]: ...
    async def resume(self, conversation: OwnedConversation, approval: DecidedApproval,
                     context: TurnContext) -> ResumeOutcome: ...
    async def is_finished(self, conversation: OwnedConversation) -> bool: ...
    async def delete_threads(self, conversation_ids: Sequence[UUID]) -> None: ...

@dataclass(frozen=True)
class TurnInput:
    content: str

@dataclass(frozen=True)
class DecidedApproval:                      # built only by refunds/decisions.py from the RLS-loaded row
    id: UUID
    conversation_id: UUID
    order_number: str
    status: Literal["approved", "rejected"]

ResumeOutcome = Literal["resumed", "continued", "already_finished"]

REFUND_NODES = frozenset({"refund_policy", "approval_gate", "execute_mock_refund", "notify_outcome"})

async def setup_checkpoints(owner_url: str, *, truncate: bool = False) -> None:
    """Owner role, autocommit: saver.setup(), then GRANT SELECT, INSERT, UPDATE, DELETE ON
    checkpoints, checkpoint_blobs, checkpoint_writes TO supportops_app; REVOKE ALL ON
    checkpoint_migrations FROM supportops_app. `truncate` is for the eval reset only."""
```
- `run_turn` saves the user message row first. It then streams `graph.astream(input, {"configurable": {"thread_id": str(conversation.id)}}, context=..., stream_mode=["custom", "updates"])`. The `input` is `{"messages": [HumanMessage(id=str(message_id), content=...)], "tenant_id", "customer_id", "agent_messages": [], "reply": None}`. The runner yields every `custom` chunk, notes `__interrupt__` in `updates`, and keeps the last `reply`. At the end it yields `AwaitingApprovalEvent()`, then `DoneEvent`. If `reply.failed`, it yields nothing more.
- `resume` reads `aget_state` and **acts only on this approval's refund work**. It continues only if `state.values["approval_id"] == str(approval.id)` and every name in `state.next` is in `REFUND_NODES`. Any other pending work, such as a later customer turn that died mid-`rag_answer`, is never run from an admin request, and the outcome is "already_finished".
  - On a pending interrupt for this approval, it runs `Command(resume={"approval_id": ...})` ("resumed").
  - On a dangling refund step with no interrupt, it runs `astream(None)` to finish that step, then **re-reads the state**. If an interrupt is now pending (for example the turn died after `request_refund` committed but before `approval_gate` ran), it sends `Command(resume=...)` in the same call ("continued").
  - Otherwise it does nothing ("already_finished").
  - The resume payload is only a wake-up signal: the nodes read the decision from the approval row.
  - `DecidedApproval` is a typed value from the decision service, not a raw id, so AC2's "only `delete_threads` takes raw UUIDs" still holds.
  - One special case: a turn that dies inside `refund_policy` after `request_refund` commits has no `approval_id` in state yet, because the node never returned. For that case only, `resume` also accepts `state.next == ("refund_policy",)` with `approval_id` unset and `pending_action.order_number == approval.order_number`. Re-running `refund_policy` is safe because of its re-entry rule (Flow, refund path step 2): it finds this approval, skips the policy, sets `approval_id` and goes on to `approval_gate`.
- `is_finished`: `aget_state(...).next == ()` and there are no pending interrupts.
- `delete_threads` calls `saver.adelete_thread(str(id))` for each id, which covers all three tables. A missing thread is a no-op, so a rerun is safe. ([AsyncPostgresSaver reference](https://reference.langchain.com/python/langgraph.checkpoint.postgres/aio/AsyncPostgresSaver))
- LangGraph is imported inside these functions, not at module top, so `import supportops.main` stays light (spec 04, R14).

CLI: `venv/Scripts/python -m supportops.graph.setup` reads `DATABASE_URL` (owner) and calls `setup_checkpoints`. It is idempotent.

### LLM non-streaming path (`llm/budgeted.py`, `llm/factory.py`, `chat/services.py`)
```python
class BudgetedModel(Runnable[list[BaseMessage], Any]):
    def __init__(self, runnable: Runnable[list[BaseMessage], Any], pool: Pool, position: int,
                 usage_of: Callable[[Any], UsageMetadata | None] = chunk_usage) -> None: ...
    async def astream(...)   # unchanged behaviour
    async def ainvoke(self, input, config=None, **kwargs) -> Any:
        """Reserve, call once, settle with usage_of(result); on an error release and re-raise.
        A structured result that was truncated (finish_reason == "length") or not parsed
        (parsed is None) settles its usage, then raises StructuredOutputFailed, so the chain
        falls through to the next model."""

async def invoke_model(chain: Runnable[list[BaseMessage], Any], messages: list[BaseMessage],
                       tracker: LlmCallTracker) -> Any:
    """The non-streaming twin of stream_answer: one llm_calls row, BudgetExhausted or
    ProviderError, shielded release in finally."""

LlmRole = Literal["answer", "classifier", "order_agent", "collect_details"]
def get_model(role: LlmRole, settings: Settings, *, start_at: str | None = None) -> Runnable: ...
```
- Classifier and details: `model.with_structured_output(Schema, method="json_schema", include_raw=True)`. `usage_of` reads `result["raw"].usage_metadata`.
- Pool reservations use a per-role estimate, not the answer's: `estimate_tokens(prompt) + ROLE_MAX_OUTPUT[role]`. The same value is passed as `max_tokens` on that role's models, so the reservation always covers the worst case. Settling with reported usage corrects the estimate, as in M3. `order_agent` uses 400 and `answer` uses `settings.llm_answer_max_tokens`.
- **The `classifier` and `collect_details` caps come from a measurement.** Both chains start at `openai/gpt-oss-20b`, a reasoning model, and Groq counts reasoning tokens toward the completion limit ([Groq reasoning](https://console.groq.com/docs/reasoning)). A small cap such as 50 would cut off the JSON. So these two caps are not guessed:
  1. In phase B, once both prompts and schemas exist and before `max_tokens` is fixed, run `scripts/smoke_llm_chain.py --structured`, locally only and never in CI. It makes one real `gpt-oss-20b` call per role at the configured `groq_reasoning_effort`.
  2. Report `completion_tokens` from `usage_metadata`, which includes the reasoning tokens, along with `finish_reason`.
  3. Set `ROLE_MAX_OUTPUT["classifier"]` and `ROLE_MAX_OUTPUT["collect_details"]` with clear headroom: at least 2× the measured value, rounded up to the next 100, and never below what the role must echo. `collect_details` repeats the customer's reason (up to about 1000 characters), so it needs 600; the classifier gets 300 for variable reasoning. Chosen values: classifier 300, `collect_details` 600.
  4. The per-role reservation estimate uses those caps.
  5. Record the measurement and the chosen caps in ADR-0026 and in a comment next to the constant.
- **A truncated or unparsed structured result falls through the chain.** `BudgetedModel.ainvoke` raises `StructuredOutputFailed` in two cases: `result["raw"].response_metadata["finish_reason"] == "length"`, or `result["parsed"] is None` (including a `parsing_error`). The reservation is settled with the reported usage, because the provider did spend those tokens. `.with_fallbacks()` then tries the next model, and only an exhausted chain becomes `ProviderError` (the `unavailable` path).
- Model order (Q2, decided): classifier and details chains start at the smallest Groq model (`start_at="openai/gpt-oss-20b"`) and fall through to Gemini; agent and answer use the full chain.
- Agent: `model.bind_tools([LookupOrderArgs, ListOrdersArgs])`.
- No chain uses both structured output and tools.
- `ChatServices` gains `classifier_chain`, `agent_chain` and `details_chain`, built once with `@cache`. Each defaults to `None`, so existing test constructors still work, and the test support fills them. ([with_structured_output, include_raw](https://python.langchain.com/api_reference/core/language_models/langchain_core.language_models.chat_models.BaseChatModel.html))

### Tools (`graph/tools.py`)
```python
class LookupOrderArgs(BaseModel):          # the schema the model sees: business args only
    order_number: str = Field(max_length=32)
class ListOrdersArgs(BaseModel):
    status: OrderStatus | None = None
    limit: int = Field(default=5, ge=1, le=10)

@dataclass(frozen=True)
class CustomerScope:                        # built from graph state, never from the model
    tenant_id: UUID
    customer_id: UUID

INJECTED_KEYS = frozenset({"tenant_id", "customer_id"})
NOT_FOUND = "I couldn't find an order with that number on your account."

async def lookup_order(engine, scope: CustomerScope, args: LookupOrderArgs) -> ToolResult: ...
async def list_orders(engine, scope: CustomerScope, args: ListOrdersArgs) -> ToolResult: ...
async def run_tool(name: str, raw_args: dict[str, Any], scope: CustomerScope,
                   context: TurnContext, conversation_id: UUID) -> ToolMessageContent:
    """Drop INJECTED_KEYS (noted in result_summary), validate the rest, run, write one
    tool_calls row, emit ToolCallEvent(name, status). Exceptions become status `error`."""
```
`lookup_order` runs `WHERE tenant_id = :t AND customer_id = :c AND order_number = :n`. Missing, another customer's and another tenant's numbers all return `NOT_FOUND` with status `ok`.

### Refund domain (`refunds/policy.py`, `refunds/service.py`)
```python
@dataclass(frozen=True)
class OrderFacts: id: UUID; order_number: str; status: str; delivered_at: datetime | None
                  total_cents: int; currency: str
@dataclass(frozen=True)
class ItemFacts:  sku: str; name: str; qty: int; price_cents: int; final_sale: bool
@dataclass(frozen=True)
class OpenRefund: id: UUID; conversation_id: UUID; status: Literal["requested","approved","executed"]

@dataclass(frozen=True)
class RuleResult: rule: int; name: str; passed: bool; detail: str
@dataclass(frozen=True)
class PolicyResult:
    eligible: bool
    rules: tuple[RuleResult, ...]          # always 5, in order
    amount_cents: int                       # sum(price_cents * qty) of non-final-sale items
    excluded_items: tuple[str, ...]         # final-sale SKUs left out (mixed order)
    def as_json(self) -> dict[str, Any]: ...  # stored in approvals.policy_result

REFUND_WINDOW = timedelta(days=30)

def check_refund_policy(order: OrderFacts, items: Sequence[ItemFacts], now: datetime, *,
                        open_refunds: Sequence[OpenRefund], conversation_id: UUID) -> PolicyResult:
    """Pure. Rule 5 passes if no open refund exists, or the only one is THIS conversation's
    `requested` refund (replay). An approved or executed one of this conversation fails."""

async def request_refund(engine, scope: CustomerScope, conversation_id: UUID, order: OrderFacts,
                         policy: PolicyResult, reason: str, reply_text: Callable[[UUID], str]
                         ) -> RequestOutcome: ...   # Created(message_id) | Replayed | Conflict
    # The "awaiting approval" assistant message is inserted only on Created, in the same
    # transaction. A replay inserts nothing and returns the existing refund and approval.
async def execute_mock_refund(engine, tenant_id: UUID, approval_id: UUID,
                              conversation_id: UUID, clock) -> ExecuteOutcome: ...  # Executed | AlreadyExecuted | Refused
async def complete_outcome(engine, tenant_id: UUID, approval_id: UUID, text: str
                           ) -> UUID | None: ...   # message id, or None if already completed
```
`refunds/templates.py` holds fixed functions: `awaiting_review(order, amount)`, `approved(order, amount)`, `rejected(order, reason)`, `ineligible(order, failed_rules)`, `not_found()`, `already_refunded(order)`, `ask_for(missing)`, and `money(cents, currency)`.

### Decisions (`refunds/decisions.py`)
```python
class Decision(StrEnum): APPROVE = "approve"; REJECT = "reject"

async def decide(engine, runner: GraphRunner, principal: Principal, scope: AdminScope,
                 approval_id: UUID, decision: Decision, reason: str,
                 context: TurnContext) -> DecisionResult: ...
# raises ApprovalNotFound (404), AlreadyDecided (409), ResumeInProgress (409), ResumeFailed (503)
```

### Conversation lock (`chat/lock.py`)
```python
class ConversationLock:
    async def release(self) -> None:
        """Idempotent and shielded. pg_advisory_unlock, then close. If the unlock fails, the
        connection is invalidated (closed, not pooled), so Postgres frees the lock."""

def build_lock_engine(settings: Settings) -> AsyncEngine:
    """A separate engine for lock connections only: APP_DATABASE_URL (app role, direct
    non-pooler host, ADR-0004), poolclass=NullPool, AUTOCOMMIT, CONNECT_ARGS. Built in
    create_app next to the app engine and disposed in the lifespan."""

async def try_lock_conversation(lock_engine: AsyncEngine, conversation_id: UUID) -> ConversationLock | None:
    """On a fresh connection from the lock engine: SET idle_session_timeout = '10min', then
    SELECT pg_try_advisory_lock(hashtextextended('conversation:' || :id, 0)). None if held
    (the connection is closed at once)."""

LOCK_IDLE_SESSION_TIMEOUT = "10min"   # longer than any turn: 4 calls x 30 s timeout + retrieval
```
Lock connections never come from the app engine's pool (`pool_size=5`, `max_overflow=5`). A turn holds its lock connection for the whole stream and also needs app-pool connections for its queries. Taking both from one pool would let 10 concurrent turns hold every connection and wait forever. With `NullPool` each lock is its own connection, opened on acquire and closed on release, so closing always frees the lock, and the app pool stays free for queries.

**Bound on lock connections.** The per-IP chat limits are hourly and daily counts, not concurrency limits, so they do not bound open lock connections at a moment in time. What the design does guarantee:
- The lock is taken **after** the per-IP limit and `chain_has_room` (customer turn steps), so a refused request never opens a lock connection.
- Each lock connection lives only while its turn or resume runs.

A hard per-process cap on concurrent lock connections is not part of this design (see the reply on design-review G2).

**Safety net for a leaked lock.** If the stream never starts and the background release is also skipped (for example at shutdown), the lock connection could stay open. Postgres then ends the session after `idle_session_timeout` (10 minutes, user-settable, Postgres 14+), which frees the lock, and the conversation accepts messages again. ([idle_session_timeout](https://www.postgresql.org/docs/current/runtime-config-client.html#GUC-IDLE-SESSION-TIMEOUT))
([Postgres advisory locks](https://www.postgresql.org/docs/current/explicit-locking.html#ADVISORY-LOCKS), [functions](https://www.postgresql.org/docs/current/functions-admin.html#FUNCTIONS-ADVISORY-LOCKS))

### Admin scope (`auth/scope.py`, `auth/tokens.py`)
```python
class SessionClaims(BaseModel):  # + demo_customer_id: UUID | None = None
REQUIRED_CLAIMS = ["sub", "tenant_id", "role", "jti", "iat", "exp"]   # decode requires these only

def create_session_token(user, settings, now, *, demo_customer: User | None = None): ...
    # exp = min(now + ttl, user.expires_at, demo_customer.expires_at)

@dataclass(frozen=True)
class AdminScope:
    kind: Literal["tenant", "customer", "none"]
    customer_id: UUID | None

async def get_admin_scope(principal=Depends(require_role(Role.ADMIN)), claims=..., engine=...) -> AdminScope
```
| Admin row `is_demo` | Claim | Customer check | Scope |
| --- | --- | --- | --- |
| false | any (ignored) | none | `tenant`: every approval in the tenant |
| true | none | none | `none`: empty list; every decision is 404 |
| true | set | exists in tenant, `role = customer`, `is_demo`, `expires_at > now` | `customer`: that customer's approvals only |
| true | set | missing or expired | 401 (session refused) |

### HTTP routes
| Method and path | Request | Response | Status codes |
| --- | --- | --- | --- |
| `POST /chat/{id}/messages` | `{content}` (unchanged) | SSE: `token`, `citation`, `replace`, `tool_call {name, status}`, `awaiting_approval {}`, `suggestions`, `done`, `error {code, message}` | 404 (not owned); 409 `awaiting_approval`; 409 `conversation_closed`; 409 `conversation_busy`; 429; 503 |
| `GET /conversations` | — (`require_role(CUSTOMER)`) | `[{id, status, created_at, updated_at}]`, newest `updated_at` first | 200, 401, 403 (admin) |
| `GET /conversations/{id}` | — (`require_role(CUSTOMER)`, then the guard; owner only) | `{id, status, starter_questions, messages: [{id, role, content, citations, created_at}]}` (from the `messages` table, `user` and `assistant` roles) | 200, 403 (admin, including the demo admin), 404, 429 (poll limit, `Retry-After`) |
| `GET /admin/approvals` | — (admin, scoped) | `[{id, status, created_at, decided_at, decision_reason, needs_retry, order_number, currency, amount_cents, refund_reason, refund_status, items: [{sku, name, size, qty, price_cents, final_sale}], policy_result}]`: rows where `completed_at IS NULL`, newest first, at most 50 | 200, 401, 403 (customer) |
| `POST /admin/approvals/{id}/decision` | `{decision: "approve"\|"reject", reason: str (1..500)}`; any other field ignored | `{approval_id, status, refund_status, completed: bool}` | 200; 403 (customer or CSRF); 404 (missing, other tenant, out of scope); 409 `already_decided`; 409 `resume_in_progress`; 422; 503 `resume_failed` (decision saved; repeat it) |
| `POST /demo/admin` | — (reads the current session cookie) | `UserInfo` + `can_return_to_customer` | 200, 503. Claim source: a valid demo-customer session sets the claim to that customer. A demo-admin session **keeps its existing `demo_customer_id`** (re-verified; never overwritten or dropped). Any other session or none gets no claim |
| `POST /demo/back-to-customer` | — (demo admin with claim) | `UserInfo` (customer session reissued) | 200; 401 (customer gone or expired); 403 (no claim) |

`GET /auth/me` adds `can_return_to_customer: bool`. `POST /conversations` is unchanged. The SPA reopens the newest open conversation itself (R35).

### SSE event types (`chat/events.py`)
```python
@dataclass(frozen=True)
class ToolCallEvent: name: ToolName; status: Literal["ok", "error", "refused"]
@dataclass(frozen=True)
class AwaitingApprovalEvent: pass
ErrorCode = Literal["budget_exhausted", "provider_error", "internal", "unavailable"]
ERROR_MESSAGES["unavailable"] = ("The assistant is temporarily unavailable. "
                                 "Please try again, or ask for a person.")
ToolName = Literal["lookup_order", "list_orders", "create_ticket", "request_refund",
                   "execute_mock_refund"]
```

### Front end
- `lib/bold.tsx`: `renderBold(text: string): ReactNode[]` splits on paired `**` into `<strong>` and text nodes. It never uses `dangerouslySetInnerHTML`.
- `hooks/useConversationPoll.ts`: `useConversationPoll(id, enabled)` polls every 4 s, then every 15 s after 3 minutes, and refetches on `visibilitychange` or `focus`.
- `api/approvals.ts`: `fetchApprovals()`, `decide(id, decision, reason)`. Both go through the existing `apiGet` and `apiPost`, which send the CSRF header.
- `api/auth.ts`: `backToCustomer()`.

### Eval CLI
`venv/Scripts/python -m eval.run --suite deterministic` also runs `eval/datasets/actions.jsonl`. It reports `intent_accuracy`, `trajectory_match`, `approval_correctness`, `scenarios_run` and per-category counts. Any `executed` refund without an `approved` approval that has `decided_by` exits non-zero right away.

## Data changes

### Migration 0005 (phase B): `tickets`, `tool_calls`, and two widened checks
- `tickets`:
  - Columns: `id uuid pk`, `tenant_id`, `conversation_id`, `customer_id`, `category` (`complaint`|`human_request`|`refund_request`), `summary text` (≤ 500), `transcript text`, `status` (`open`|`closed`, default `open`), `created_at`.
  - FKs: `(tenant_id, conversation_id) → conversations ON DELETE CASCADE` and `(tenant_id, customer_id) → users ON DELETE CASCADE`.
  - `UNIQUE (tenant_id, conversation_id, category)` (R9 idempotency) and `UNIQUE (tenant_id, id)`.
- `tool_calls`:
  - Columns: `id`, `tenant_id`, `conversation_id`, `tool_name` (CHECK in the five `ToolName` values), `args jsonb` (object), `result_summary text` (≤ 500), `status` (`ok`|`error`|`refused`), `latency_ms ≥ 0`, `created_at`.
  - FK `(tenant_id, conversation_id) → conversations ON DELETE CASCADE`.
  - Index `(tenant_id, conversation_id, created_at)`.
- Both tables: `ENABLE` + `FORCE ROW LEVEL SECURITY`, the `tenant_isolation` policy with the same `CURRENT_TENANT` constant as 0004, and `GRANT SELECT, INSERT, UPDATE, DELETE` to `supportops_app`.
- `llm_calls.role` CHECK widened to `('answer', 'classifier', 'order_agent', 'collect_details')` (R13).
- `rate_counters.scope` CHECK widened with `'conversation_poll_ip_minute'` (R34).
- Downgrade drops both tables. It re-adds the narrow checks as `NOT VALID`, so rows written with the new values stay and the downgrade cannot fail (expand-only; spec review F21).

### Migration 0006 (phase C): `refunds`, `approvals`
- `refunds`:
  - Columns: `id`, `tenant_id`, `conversation_id`, `order_id`, `customer_id`, `amount_cents > 0`, `currency`, `reason text` (CHECK `char_length ≤ 500`), `status` (`requested`|`approved`|`rejected`|`executed`), `mock bool NOT NULL DEFAULT true CHECK (mock)`, `created_at`, `updated_at`, `executed_at` (CHECK `executed_at IS NULL OR status = 'executed'`).
  - FKs: `(tenant_id, order_id) → orders`, `(tenant_id, conversation_id) → conversations` and `(tenant_id, customer_id) → users`, all `ON DELETE CASCADE`.
  - `UNIQUE (tenant_id, id)`.
  - **Partial unique index `uq_refunds_one_open ON refunds (tenant_id, order_id) WHERE status IN ('requested','approved','executed')`** (R19).
- `approvals`:
  - Columns: `id`, `tenant_id`, `conversation_id`, `refund_id`, `status` (`pending`|`approved`|`rejected`), `policy_result jsonb`, `prior_status` (`active`|`escalated`), `decided_by uuid NULL`, `decided_at`, `decision_reason` (≤ 500), `completed_at`, `outcome_message_id uuid NULL` (set in the same transaction as `completed_at`, so a replayed `notify_outcome` can append the same message to state), `created_at`.
  - CHECK `(completed_at IS NULL) = (outcome_message_id IS NULL)`.
  - FKs: `(tenant_id, refund_id) → refunds` and `(tenant_id, conversation_id) → conversations`, both `ON DELETE CASCADE`; `(tenant_id, decided_by) → users` (MATCH SIMPLE).
  - `UNIQUE (refund_id)`.
  - CHECK `(status = 'pending') = (decided_by IS NULL AND decided_at IS NULL)` and CHECK `completed_at IS NULL OR status <> 'pending'`.
  - Index `(tenant_id, completed_at, created_at)` for the queue.
- RLS forced, policy and grants exactly as in 0005.
- Downgrade drops `approvals`, then `refunds`.

There is no separate `(conversation_id, order_id)` index. `uq_refunds_one_open` is stricter: one open refund per order across all conversations. `request_refund` does `INSERT ... ON CONFLICT (tenant_id, order_id) WHERE status IN (...) DO NOTHING RETURNING id`. On a conflict it reads the open refund. If that refund is this conversation's `requested` one, the request is a replay and returns the existing refund and approval. Otherwise it is a `Conflict`, and the customer hears "this order already has a refund". This gives R20's behaviour: a re-run finds the existing rows, and a request after a rejection inserts new ones, because a `rejected` refund falls outside the index.

### Checkpoint tables (not Alembic)
`checkpoints`, `checkpoint_blobs`, `checkpoint_writes` and `checkpoint_migrations` are created by `saver.setup()` through `python -m supportops.graph.setup`, run after `alembic upgrade head` in the runbook, the `migrated` test fixture, the eval reset and CI. Rollback is `DROP TABLE` of the four tables by the owner, in the runbook only. After a library upgrade, rerun `setup()`.

**Checkpoint size per turn (estimate).** One checkpoint is written per super-step, and a turn runs 3 to 6 of them. Each `checkpoints` row is about 1 to 2 KB. `checkpoint_blobs` stores one blob per changed non-primitive channel. `messages` is re-serialized whole each time it changes, about twice a turn, at roughly 0.5 KB per message. `checkpoint_writes` adds 5 to 10 rows of about 0.5 KB.

So turn *k* costs about 12 KB + 2*k* KB, and a 10-turn conversation is about 225 KB. Retrieved chunks are not kept in state, only the reply and citation ids, which keeps blobs small.

The demo can serve at most about 250 turns a day (pool-bound), and demo conversations are deleted within about 30 h. That keeps live checkpoint data in the single-digit MB on Neon's 1 GB. Non-demo threads grow until M7's pruning job.

### Models (`db/models.py`)
Add `Ticket`, `ToolCall`, `Refund` and `Approval`, matching the migrations. Widen the `LlmCall` and `RateCounter` checks.

## Flow

```mermaid
sequenceDiagram
    actor C as Customer SPA
    actor A as Admin SPA
    participant API as api/chat.py · api/approvals.py
    participant L as chat/lock.py
    participant R as graph/runner.py
    participant G as Graph nodes
    participant DB as Postgres (app role, RLS)
    C->>API: POST /chat/{id}/messages "refund VO-10023, wrong size"
    API->>DB: load_owned_conversation (404), status (409 awaiting/closed)
    API->>DB: chat limit (429); pool room (429)
    API->>L: try_lock_conversation (409 conversation_busy)
    API->>DB: re-read status under lock (409)
    API-->>C: 200 text/event-stream
    API->>R: run_turn(owned, input, context)
    R->>DB: insert user message (id = HumanMessage.id)
    R->>G: astream(input, thread_id = conversation.id)
    G->>G: classify_intent (call 1) → refund
    G->>G: collect_details (call 2) → {order_number, reason}
    G->>DB: refund_policy: order + items + open refunds (RLS, customer filter)
    G->>G: check_refund_policy(now) → eligible, amount from items
    G->>DB: one tx: refund(requested) + approval(pending, prior_status) + status awaiting_approval + tool_calls(ok) + assistant message
    G-->>C: tool_call {request_refund, ok}, token (awaiting text)
    G->>G: approval_gate: interrupt()
    R-->>C: awaiting_approval, done
    API->>L: release lock
    loop every 4 s, then 15 s
        C->>API: GET /conversations/{id} (poll limit)
    end
    A->>API: POST /admin/approvals/{id}/decision {approve, reason}
    API->>DB: load approval (RLS) → scope check (404) → load_owned_conversation(approval.conversation_id)
    API->>DB: one tx: UPDATE approvals ... WHERE status='pending'; UPDATE refunds SET approved WHERE status='requested'
    API->>L: try_lock_conversation (409 resume_in_progress)
    API->>R: resume(owned) → Command(resume)
    R->>G: approval_gate re-runs, interrupt() returns, reads approval ROW → approved
    G->>DB: execute_mock_refund: re-read row; UPDATE refunds SET executed WHERE status='approved'; tool_calls(ok); log line
    G->>DB: notify_outcome: one tx: completed_at (WHERE NULL) + outcome message + status = prior_status
    API-->>A: 200 {status: approved, refund_status: executed, completed: true}
    C->>API: GET /conversations/{id} → outcome message, status active
```

**Steps of a customer turn.**
1. Validate the length and that the message is not empty (422).
2. `load_owned_conversation` → 404 for missing, another customer's or another tenant's conversation, with the same body (R2, AC3).
3. Status `awaiting_approval` → 409 `awaiting_approval`. Status `closed` → 409 `conversation_closed`. `active` and `escalated` continue (R10, R23).
4. The per-IP chat limit (429), `chain_has_room` (429 `budget_exhausted`), the Groq key and the runner (503). These are M3's checks, in M3's order, and they run **before** the lock, so a refused request never opens a lock connection. A message that then gets 409 busy has already used one count of its allowance; that is accepted.
5. `try_lock_conversation` (lock engine, `NullPool`) → `None` gives 409 `conversation_busy` (R26). From here on, every refusal releases the lock.
6. Re-read the status under the lock. If it changed to `awaiting_approval`, return 409. This closes the race with a refund turn that just ended. No message is saved and no model is called before this point (R23).
7. Return the `EventSourceResponse`. The lock is released in the generator's `finally` and also by a response `background` task. Release is idempotent, so a stream that never starts still frees it. `idle_session_timeout` is the last safety net.
8. The runner saves the user message, builds the input and streams the graph.
   - A disconnect cancels `astream`. Each node's tracker releases its reservations in a shielded `finally` (M3, R42). The checkpoint stays at the last completed super-step.
   - On the next turn a new input starts a fresh run from `START`. LangGraph discards the unfinished tasks, and the user message is added once, because `add_messages` replaces messages by id (R3, AC36).
9. Node paths and LLM calls (R12):

   | Path | Nodes | LLM calls |
   | --- | --- | --- |
   | `question` | `rag_answer` (M3 retrieve, abstain, stream, citation check, save) | 2 |
   | `order` | `order_agent` ⇄ `order_tools`, then a non-streamed summary | ≤ 3; a 4th call only if the model asks for tools again |
   | `refund` | `collect_details`, then code | 2, with one spare |
   | `complaint`, `human` | `escalate` | 1 |
   | `other` | `fixed_reply` | 1 |

   `CallCounter.take()` runs before every call. When it raises `TurnCapReached`, the node saves the fixed cap message and ends the turn.
10. The classifier fails, or every pool is full: the turn sends `error {unavailable}` and no `done`. Nothing is routed to `rag_answer`, no ticket is created and the status is unchanged (R12).
11. The runner sends `done` with the saved reply's message id. On an interrupt it sends `awaiting_approval` first.

**Refund path details (phase C).**
1. `collect_details` merges the extracted `{order_number, reason}` into `pending_action`. If a field is missing, it saves `ask_for(missing)` and ends the turn with `pending_action` set. The classifier is told that `pending_action` is set, and code keeps the intent `refund`, except that `human` and `complaint` win and clear `pending_action` (R22, Q4).
2. `refund_policy` loads the order by `(tenant, customer, order_number)`.
   - Not found: the `not_found()` template. The `tool_calls` row is `request_refund`, status `ok`, summary "order not found".
   - **Re-entry check (before the policy).** The node (not the pure function) first looks for this conversation's own refund for that order whose approval has `completed_at IS NULL`, in any refund status (`requested`, `approved`, `rejected` or `executed`). If it finds one, this run is a replay of a turn that died after `request_refund` committed. It skips `check_refund_policy`, writes no rows and no message, sets `approval_id`, clears `pending_action` and continues to `approval_gate`. This keeps a late replay from failing rule 5 on its own `approved` refund, and from failing the time rules (1–2). `repositories/refunds.find_unfinished_for_order(session, tenant_id, conversation_id, order_id)` does the lookup.
   - Found and no unfinished refund: it loads the items and the open refunds for the order (any conversation, RLS) and calls `check_refund_policy`.
     - Ineligible: no rows are written. It saves `ineligible(order, failed_rules)`, the `tool_calls` status is `refused`, and `pending_action` is cleared (R21).
     - Eligible: it calls `request_refund`, which runs everything in one transaction. It reads the conversation `FOR UPDATE` to get `prior_status`, does the conditional insert above, inserts the approval (`ON CONFLICT (refund_id) DO NOTHING`, then reads it), sets the status to `awaiting_approval`, and writes the `tool_calls` row. **Only on `Created`** does it also insert the assistant message `awaiting_review(...)`; the node appends that message to state with the same id. A `Replayed` result inserts no message and the node appends nothing, so a re-run never shows "awaiting review" twice. A `Conflict` instead writes `tool_calls` `refused` (rule 5) and saves `already_refunded(order)`.
   - **`pending_action` is cleared on every terminal refund outcome:** `Created`, `Replayed`, not found, `Conflict`, ineligible, and the re-entry path. It stays set only while `collect_details` is still asking for a missing field. So after any refund outcome, the next message is classified freely (R22).
3. `approval_gate` contains only `interrupt({"approval_id": ...})`, followed by a re-read of the approval row. Anything before `interrupt()` in this node is a read, so re-running the node on resume is safe (ADR-0011).
4. `execute_mock_refund` re-reads the approval under RLS. It refuses (`tool_calls` `refused`) unless `status = 'approved'` and `decided_by IS NOT NULL`. It then runs `UPDATE refunds SET status='executed', executed_at=now WHERE id=:r AND status='approved'` and, **in the same transaction**, inserts the `tool_calls` `ok` row when one row was updated. The log line `mock refund executed refund_id=… amount_cents=…` is written after that transaction commits. With zero rows updated, the refund was already executed by an earlier run whose audit row committed with it, so this run writes nothing (R25, R28).
5. `notify_outcome` runs `UPDATE approvals SET completed_at = now() WHERE id = :a AND completed_at IS NULL RETURNING prior_status, status, decision_reason`. If a row comes back, it inserts the outcome message from `approved(...)` or `rejected(...)` and sets the conversation status to `prior_status`, all in the same transaction, and returns that message to state `messages` with the same id. If no row comes back, the outcome was already saved: it reads `approvals.outcome_message_id` and the message, and appends it to state (a no-op if `add_messages` already has that id). It makes no LLM call (R27).

**Steps of a decision (R24, R26).**
1. `require_role(ADMIN)` → 403 for a customer. CSRF is checked app-wide → 403.
2. `get_admin_scope` resolves the scope (table above).
3. Load the approval with its refund under RLS. Missing, another tenant's or out-of-scope → 404, before anything else.
4. `load_owned_conversation(principal, approval.conversation_id)`. The id comes from the row; nothing is read from the body.
5. Status `pending`: one committed transaction runs `UPDATE approvals SET status, decided_by, decided_at, decision_reason WHERE id AND status='pending'` and `UPDATE refunds SET status = approved|rejected WHERE id AND status='requested'`. If zero approval rows are updated, re-read the approval and go to step 6.
6. Already decided:
   - A different decision → 409 `already_decided`.
   - The same decision with `completed_at` set → **200 with the saved state** (`completed: true`). No lock is taken and the graph is not touched (E2).
   - The same decision with `completed_at` still `NULL` → this is a retry; go on.
7. `try_lock_conversation`. If it is held → 409 `resume_in_progress`.
8. Under the lock, `runner.resume(owned, DecidedApproval(...), context)`. It continues only this approval's refund steps (see the runner), never another turn's work. This covers a pending interrupt, and also a dangling step: for example, the customer's turn was killed after `request_refund` committed but before `approval_gate` ran. The runner finishes that step with `astream(None)`, re-reads the state, and sends `Command(resume=...)` to the interrupt that is now pending, all in this one call. So one approve still executes the refund. If it raises, the decision stays saved, the error is logged and the response is 503 `resume_failed`. The queue then shows the row with Retry (`needs_retry`), because `completed_at` is still `NULL`.
9. Release the lock. Return 200, with `completed` re-read from `approvals.completed_at IS NOT NULL`. A repeat after completion stops at step 6 and has no effect.

**Ticket logging (R11).** `escalate` and `refund_fallback` each write one `create_ticket` `tool_calls` row with status `ok` and emit `tool_call {create_ticket, ok}`. This includes the idempotent repeat: the row is still written, and `result_summary` notes "existing ticket T-xxxx". The ticket insert and its `tool_calls` row share one transaction.

**Phase B fallback (if C slips).** The `refund` edge goes to `refund_fallback`. That node calls the ticket repository with category `refund_request`, writes the `create_ticket` row as above, leaves the status unchanged and replies with a fixed text. Migration 0006 is not created.

**Demo cleanup (R32).** For each tenant:
1. `expired_demo_conversation_ids` in a tenant session.
2. `runner.delete_threads(ids)`.
3. `delete_expired_demo_users` in a new tenant session. Cascades remove conversations, messages, tickets, tool calls, refunds and approvals.

A crash between steps 2 and 3 leaves the users, so the next run finds the same ids again. If the runner is `None`, the purge is skipped with a warning, so raw-text checkpoints are never orphaned.

## Error handling
| Failure | What the user sees | What is logged |
| --- | --- | --- |
| Conversation missing or not owned (chat, history, decision) | 404 `Not found` (same body) | nothing beyond the access log |
| Chat while `awaiting_approval` or `closed` | 409; SPA shows "awaiting review" or "conversation closed" | info |
| Turn or resume already running | customer 409 `conversation_busy` ("still answering, try again"); admin 409 `resume_in_progress` ("resume in progress, retry") | info |
| `CHECKPOINT_DATABASE_URL` unset | 503 "Chat is not configured" | warning once per process |
| Checkpoint pool cannot connect (Neon waking) | `error {internal}` in the stream; the user message stays saved | exception with class name only |
| Classifier fails or every pool is full | `error {unavailable}` with the fixed text; no ticket, status unchanged | `llm_calls` row `error`/`refused`; warning |
| Answer call fails (question path) | M3's `budget_exhausted` / `provider_error` events, unchanged | as M3 |
| Per-turn cap reached | fixed assistant message "I couldn't finish that. Please rephrase, or ask for a person." | info `turn cap reached` with path |
| Tool raises | `tool_call {name, error}`. The agent's next call sees "tool failed". If the cap is hit, the cap message | `tool_calls` row `error`; exception class only |
| LLM passes `tenant_id`/`customer_id` | nothing visible; the call runs in the session scope | `tool_calls.result_summary` notes "ignored injected keys: tenant_id" |
| Order not found (any reason) | "I couldn't find an order with that number on your account." | `tool_calls` `ok`, summary "not found" |
| Refund ineligible | fixed template naming each failed rule | `tool_calls` `refused` with the failed rule numbers |
| Refund race lost (unique index) | "This order already has a refund request." | `tool_calls` `refused`, rule 5 |
| Decision for a different outcome than saved | 409 `already_decided` | info |
| Resume raises after the decision is saved | 503 `resume_failed`; queue shows Retry | exception; approval id |
| `execute_mock_refund` without an approved row | no refund change; outcome template follows the row | `tool_calls` `refused`; warning |
| Lock unlock fails | none | warning; connection invalidated |
| Poll over 60/min/IP | 429 with `Retry-After`; SPA keeps its timer | info |
| Decision reason > 500 chars | 422 | none |
| Extracted refund reason > 500 chars | nothing; stored and shown cut to 500 characters (Q3) | none |
| Turn killed between `request_refund` commit and `approval_gate` | chat stays "awaiting review" (status was committed); the admin's one approve finishes the dangling step and the resume | info `resume continued dangling step` |
| Turn killed inside `refund_policy` after `request_refund` committed | chat stays "awaiting review"; after the approve, the re-run skips the policy (re-entry rule) and the refund executes | info `refund_policy re-entry` |
| Repeat decision on a completed approval | 200 `completed: true`; the graph is not touched | info |
| Pending non-refund work during a decision retry | the resume does nothing to it ("already_finished"); the customer's next message starts fresh | info |
| Structured output truncated (`finish_reason=length`) or unparsed | next model in the chain answers; if all fail, `error {unavailable}` | warning per attempt (class name and `finish_reason` only); usage settled |
| Leaked lock connection (stream never started and release skipped) | that conversation answers 409 busy for at most 10 minutes | Postgres ends the session (`idle_session_timeout`) |
| More concurrent turns than the app pool | none: lock connections come from the `NullPool` lock engine, so queries never wait on locks | none |
| Demo-admin claim customer expired | 401; SPA shows "session expired" | info |
| Cleanup: `delete_threads` or user delete fails for a tenant | none | exception; the next run retries; other tenants continue |

## Security, privacy and isolation
- **Checkpoint access only through the guard.** `graph/runner.py` is the only module that imports `langgraph.checkpoint`, and its turn, resume and finished-check methods take `OwnedConversation`, which only `load_owned_conversation` builds. `delete_threads(ids)` is the single raw-id function, and only `demo/cleanup.py` calls it, with ids read from expired demo users. AC2 enforces all three facts with an AST test. A route-coverage test lists every route whose dependencies include `get_graph_runner` (`POST /chat/{id}/messages` and `POST /admin/approvals/{id}/decision`) and checks that each calls the guard first. `GET /conversations/{id}` reads only `messages`, never graph state. It and `GET /conversations` require the customer role, so no admin (including the demo admin) can read a visitor's chat by id, even though the guard alone would allow tenant admins.
- **Scope comes from state, set by the runner.** The runner writes `tenant_id` and `customer_id` from `OwnedConversation` on every turn. `run_tool` builds `CustomerScope` from state. The model-facing schemas (`LookupOrderArgs`, `ListOrdersArgs`) have no ID fields, and any injected keys are dropped before validation (R7). Every order query filters by tenant and customer and also runs under RLS.
- **The model cannot move money.** The LLM supplies only `order_number` and `reason`, through `collect_details`. The amount is computed in `check_refund_policy` from `order_items`. No LLM-bound tool can execute a refund. `executed` is written only by `refunds/service.execute_mock_refund`, which trusts only the approval row. AC14 greps the code for `'executed'` writes. The resume payload is ignored, and nodes read the decision from the row.
- **Decision safety.** It requires the admin role, CSRF and the scope check. The thread comes from the approval row. The atomic `WHERE status='pending'` update is written before the resume. The lock serializes resumes, and a different repeat decision gets 409. Chat messages cannot reach the decision code (R29), and customers get 403 on `/admin/*` from `require_role`.
- **Duplicates.** Rule 5 in code, plus `uq_refunds_one_open` in the database.
- **Demo-admin scope.** It lives in the session claim, never in the shared admin row. It is re-verified against `users` on every admin approvals request, and the token's `exp` is never later than the customer's `expires_at`. Unknown-scope approvals are 404, not 403, so their existence never leaks.
- **Untrusted text.** Refund and decision reasons are capped at 500 (DB CHECK and Pydantic) and rendered as React text nodes. `renderBold` emits only `<strong>` and text (AC10, AC37). The `tool_call` SSE event carries only name and status (R11).
- **Privacy (until M6).** Checkpoints, `tickets.transcript` and `tool_calls.args` hold raw text on fictional demo data. Checkpoints are deleted with expired demo users. Logs carry ids and class names, never message text or provider error messages (as in M3).
- **RLS.** All four new tables have forced RLS with the standard policy. The isolation catalog test and the per-table cross-tenant read test cover them (AC11).

## Test strategy
Tests for isolation, approvals and resume are written first. Integration tests use the Neon `test` branch through the existing fixtures. The `migrated` fixture also runs `setup_checkpoints`.

| Acceptance criterion | Test type (unit, integration, e2e) | What it checks |
| --- | --- | --- |
| AC1 | integration | The M3 chat, abstain and answer tests and the deterministic retrieval eval pass with the phase-A graph. A new test compares SSE event sequences and `messages`/`llm_calls` rows of `answer_turn` with `runner.run_turn` on the same fakes. Phase B: the test default is a fake classifier answering `question` on its own fake pool; only tests counting every `llm_calls` row gain a `role = 'answer'` filter (Q1) |
| AC2 | unit | AST scan of `backend/src`: only `graph/runner.py` imports `langgraph.checkpoint`. `inspect` of `GraphRunner` methods: only `delete_threads` has a `UUID`/`Sequence[UUID]` parameter. Grep: only `demo/cleanup.py` calls `delete_threads` |
| AC3 | integration | Another customer's, another tenant's and a missing conversation → identical 404 on `GET /conversations/{id}` and `POST /chat/{id}/messages`. Owner SQL counts checkpoint rows for that `thread_id` before and after: unchanged. An admin, including the demo admin with a claim, calling `GET /conversations/{id}` or `GET /conversations` → 403 (G1) |
| AC4 | integration | Turn 1, dispose app, engine and runner, rebuild them. Turn 2's classifier and answer prompts contain turn 1. `GET /conversations/{id}` returns the messages and status |
| AC5 | integration | `GenericFakeChatModel` classifier scripts, one per intent → expected node (via `tool_call`/`llm_calls` roles and saved text). `pending_action` set → `refund`, but `human` or `complaint` → `escalate` with `pending_action` cleared (Q4). "yes" with `human_offered` → `escalate` |
| AC6 | integration | `lookup_order` VO-10023 returns the real status. Fixture orders with distinct numbers for customer 2 and tenant B → identical `NOT_FOUND`. Args with `tenant_id`/`customer_id` → own scope used, `result_summary` notes it |
| AC7 | integration | A complaint creates one ticket with the transcript and `escalated`. The same message again → still one ticket. The next message → 200 stream. Each escalation writes one `create_ticket` `tool_calls` row (`ok`) and one `tool_call` event; the repeat's row notes the existing ticket (G6) |
| AC8 | integration | Each tool call (`lookup_order`, `list_orders`, `create_ticket` from `escalate` and `refund_fallback`, `request_refund`, `execute_mock_refund`) → one `tool_calls` row and one `tool_call` event. An ineligible refund → `refused` |
| AC9 | integration | A fake agent that always returns tool calls → stops after 4 calls with the cap message. 4 `llm_calls` rows. `rate_counters.tokens_reserved` back to 0, also after a disconnect mid-turn. Classifier raising / pools full → `error {unavailable}`, no ticket, no `answer` row. `invoke_model` writes `classifier`/`order_agent`/`collect_details` rows. Chains inspected: no `with_structured_output` + `bind_tools` on one runnable; classifier and details use `method="json_schema"` with `include_raw=True` and start at `gpt-oss-20b`. Reservation test: a classifier call reserves `estimate_tokens(prompt) + ROLE_MAX_OUTPUT["classifier"]` (the measured cap), not the answer's `+ llm_answer_max_tokens`. **Fall-through tests (E4):** a fake first slot returning `finish_reason="length"`, and one returning `parsed=None` with a `parsing_error`, each → the second slot answers; both slots' usage is settled (no leaked reservation); one `llm_calls` row with `fallback_used = true`. All slots truncated → `error {unavailable}`. Migration: rows with new roles survive downgrade 0005→0004 and upgrade again |
| AC10 | unit (Vitest) | `**x**` → `<strong>x</strong>`. `<script>` and `<b>` render as text |
| AC11 | integration | `test_rls_catalog` lists `tickets`, `tool_calls`, `refunds`, `approvals` as RLS enabled and forced. The app role with tenant B reads 0 tenant-A rows from each |
| AC12 | unit | Table test of `check_refund_policy` with a frozen `now`: each rule pass/fail. Day 30 passes, day 31 fails. Mixed order → exact cents of regular items with `excluded_items`. All-final-sale → rule 3 fails |
| AC13 | integration | A second conversation for an order with a `requested`/`approved`/`executed` refund → refused, rule 5. `rejected` → allowed. Replay → eligible, no insert. Two concurrent `request_refund` calls (`asyncio.gather`) → one row. A raw insert as the app role hits `uq_refunds_one_open` |
| AC14 | integration + unit | An eligible turn → one `requested`, one `pending`, `awaiting_approval`, and `runner.is_finished` false. SSE ends `awaiting_approval`, `done`. Ineligible → no rows, rule named. Unit grep: `'executed'` is written only in `refunds/service.py::execute_mock_refund` |
| AC15 | integration | "I want a refund" → ask for the order number, `pending_action` set. The reply "VO-10023, too small" → continues to `awaiting_approval`. **`pending_action` cleared on every terminal outcome (E3):** after `Created`, `Replayed`, not found, `Conflict` and ineligible, state `pending_action` is `None`. After an approved refund completes, "what is your return window?" routes to `rag_answer`; after a not-found refund, "hi" routes to `fixed_reply` |
| AC16 | integration | While `awaiting_approval`: POST → 409, message count unchanged, no new `llm_calls` row |
| AC17 | integration | `execute_mock_refund` with pending, rejected, or `decided_by` NULL (set by owner SQL bypassing the check in a test-only fixture) → refused, refund unchanged. Approve → `executed`. A body with a forged `conversation_id`/`thread_id` is ignored. **Audit atomicity (G7):** fail the transaction (patched `tool_calls` insert raises) → the refund stays `approved` with no `ok` row; replaying `execute_mock_refund` after a successful run → zero rows updated, no second `tool_calls` row, and the first `ok` row exists |
| AC18 | integration | Monkeypatch `GraphRunner.resume` to raise once → 503 with the decision saved. Repeat → 200, one `executed`, one outcome message. Opposite decision → 409. Repeat after completion → no change. `GET /admin/approvals` shows `needs_retry` until `completed_at`. **Dangling-step test:** a turn is killed (task cancelled via a patched `approval_gate` that is never reached) right after `request_refund` commits; the checkpoint has `next = ("approval_gate",)` and no interrupt. One approve → `resume` returns "continued", the refund is `executed`, there is one outcome message, and `is_finished` is true. **Killed inside `refund_policy` (E1):** the turn is cancelled after `request_refund` commits but before the node returns (`next = ("refund_policy",)`, no `approval_id` in state). Approve first, then the resume: the re-entry rule skips the policy (no rule-5 failure on its own `approved` refund), and the result is one `executed` refund, one outcome message, `completed_at` set and the conversation status restored to `prior_status`. **Resume never runs other work (E2):** approve and complete; then a later customer turn is killed mid-`rag_answer`; repeating the approve → 200 with `completed: true`, no lock taken, no new `llm_calls` row, no new `messages` row, and the checkpoint is unchanged. Also: a dangling non-refund step with `completed_at` still `NULL` → `resume` returns "already_finished" without running it |
| AC19 | integration | Reject → refund `rejected`. Tenant-B admin deciding tenant-A approval → 404, checkpoint rows unchanged, still `pending`. Customer on `/admin/approvals` → 403. Chat "approve my refund" while active → approval still `pending` |
| AC20 | integration | After the decision, `GET /conversations/{id}` returns the outcome message equal to the template. The SSE log of the resume is empty. The resume makes 0 `llm_calls` rows. After the resume, the last state message has the same id and text as the outcome row in `messages`; a replayed `notify_outcome` adds no second message to either store |
| AC21 | integration | After a full approve: `tool_calls` order `request_refund`, `execute_mock_refund`. The approval is decided then completed. The refund goes `requested`→`approved`→`executed` (`updated_at`, `executed_at`) |
| AC22 | integration | Two demo customers request refunds. The demo admin from customer 1 lists only theirs and gets 404 deciding customer 2's. The real admin lists both. Back to my chat → customer cookie. Try as admin without a cookie or with an expired one → empty scope. Try as admin again from the demo-admin session (claim = customer 1) → the new token keeps `demo_customer_id` = customer 1 and still lists their approval. Customer expired → 401 |
| AC23 | integration | Cleanup with a frozen `now`: no checkpoint rows and no refunds/approvals/tickets/tool_calls for the expired user. An unexpired user's checkpoints remain. With `delete_expired_demo_users` patched to raise after `delete_threads` → rerun completes clean |
| AC24 | unit (Vitest, fake timers) | The queue renders rules and sends approve/reject with `X-CSRF-Token`. The chat shows "awaiting review", polls every 4 s, every 15 s after 3 minutes, refetches on focus, shows the outcome, and reloads after remount |
| AC25 | integration (eval) | `eval.run --suite deterministic` exits 0. ≥ 20 scenarios, every category present, `approval_correctness = 1.0`. `ChatGroq`/`ChatGoogleGenerativeAI` patched to raise |
| AC26 | unit | `scripts/check.sh` passes in CI. A repo test greps `docs/01-architecture.md` for the revised rule 5 text |
| AC27 | integration | After setup: `max(v) from checkpoint_migrations == len(AsyncPostgresSaver.MIGRATIONS) - 1`. `has_table_privilege` as the app role: exactly S/I/U/D on the three tables, no `TRUNCATE`/`REFERENCES`/ownership, nothing on `checkpoint_migrations`. Pool kwargs asserted. The test runs on the selector loop |
| AC28 | integration | "hi" and "thanks" → fixed reply, no ticket, no `tool_calls` row, status unchanged. A complaint, "I want a person", and "yes" after an abstention each → one ticket, `escalated`, and one `create_ticket` `tool_calls` row |
| AC29 | integration | Rejected then a new request in the same conversation → new refund and approval rows, old ones kept. Re-run while `requested` → no refund, approval or `messages` insert (`Replayed`), and exactly one "awaiting review" message in `messages` and in state |
| AC30 | integration | Two concurrent identical decisions → one `executed`, one outcome. The loser gets 409 `resume_in_progress` or 200 with the same body. A customer POST while the lock is held → 409 `conversation_busy`. Killing the lock connection (`pg_terminate_backend` as owner) frees the lock. **Stream never started (G3):** open the stream and disconnect before the first event → a second message is accepted (200). With release patched out, a lock connection whose session exceeds a test-shortened `idle_session_timeout` is ended by Postgres and the lock is free. A request refused by the per-IP limit opens no lock connection (`pg_stat_activity` count unchanged). "Finished" asserted with `runner.is_finished`. **No-deadlock test:** 12 concurrent turns on 12 conversations (more than `pool_size + max_overflow` = 10) with a slow fake model all finish within a timeout; each lock used its own `NullPool` connection, and the app pool shows no timeout |
| AC31 | integration | Revision 0005 creates only `tickets`, `tool_calls`. 0006 creates only `refunds`, `approvals`. Each downgrade removes only its own tables |
| AC32 | unit (Vitest) | With conversations `[closed newer, awaiting older]`, the SPA opens the awaiting one and never calls `POST /conversations`. With none open it creates one. The page shows `messages` rows from the API |
| AC33 | unit | Repo test: the runbook has "Migrations before merge" listing 0005, 0006, the setup command, adding `CHECKPOINT_DATABASE_URL` to the VM's `app.env`, copying `deploy.sh` to the VM with a `sha256sum` comparison, and the upgrade note. Both env examples contain `CHECKPOINT_DATABASE_URL`, and `deploy.sh` lists it as a required key |
| AC34 | integration | `check_refund_policy` + `request_refund` replay for the own `requested` refund → eligible, no row, and no new assistant message. After `approved` or `executed` → rule 5 fails |
| AC35 | integration | `escalated` conversation → refund → approve → `escalated`. `active` → `active` |
| AC36 | integration | Cancel the stream after the classifier's `updates` chunk. The next turn's state has each `HumanMessage` once (ids unique), and `messages` table rows = previous + new turn. For each path (question, order, escalate, fixed reply, refund ask, awaiting review), the assistant message ids in state equal those in `messages` |
| AC37 | integration + unit | Decision reason 501 chars → 422. A 700-char extracted refund reason is stored and displayed as exactly 500 chars (Q3). `<script>` in either reason renders as text in the queue and the outcome bubble |
| AC38 | integration | Table test of the four scope cases, plus "Try as admin" called again from a demo-admin session: the claim is kept as it was (a set claim stays the same customer; an empty one stays empty). Two concurrent demo-admin cookies on the shared row with different claims each see only their customer |
| AC39 | integration | 100 polls do not change `chat_ip_hour`/`chat_ip_day` counters. The 61st poll in a minute → 429 |
| AC40 | integration | One case per R11 status (not found `ok`, stripped `ok`, ineligible `refused`, unapproved execute `refused`, exception `error`). The SSE `tool_call` payload keys are exactly `{name, status}` |
| AC41 | unit | `history_window(messages, n=10)` with 14 messages → the prompts of classifier, agent and details hold exactly the last 10 (RAG further trims to M3's 4 / 500-token cap) |

## Alternatives considered
1. **LangGraph's prebuilt `ToolNode` with `InjectedState`** for the order tools. ADR-0011 and the roadmap name it. Not chosen, because every call must also write a `tool_calls` row, emit a `tool_call` event, note stripped ID keys and count against the per-turn cap. Wrapping `ToolNode` for all four adds more hidden behaviour than a 40-line `order_tools` node that does exactly these steps. The graph still has an explicit agent ⇄ tools loop, so the design is the same and only the executor is ours. ADR-0026 records this refinement of ADR-0011.
2. **Resume in a background task (return 202 at once).** Not chosen. The resume makes no LLM call and runs in well under a second. Running it inside the request gives the admin a definite result (200, 409 or 503), makes "repeat the same decision" the only recovery path, and needs no job type or status polling for admins.

## Risks and constraints
- **Free-tier request pools.** Groq allows 100 requests per model per day, and the demo uses 80 % of that. A question now costs 2 calls and an order lookup up to 3, so the primary model serves about 30 to 40 turns a day before the chain falls through to the next model and then Gemini. Mitigation: the per-turn cap of 4, `chain_has_room` before the stream, and Q2 (start the classifier lower in the chain).
- **LangGraph semantics.** Two behaviours matter: a new input on a thread with an unfinished step starts fresh, and an interrupted node re-runs on resume. Both are pinned by tests (AC36, AC18, AC29). Versions are pinned in `uv.lock`, and the runbook says to rerun `setup()` on any `langgraph-checkpoint-postgres` upgrade. ([Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts), [Persistence](https://docs.langchain.com/oss/python/langgraph/persistence))
- **Neon connections.** The checkpoint pool holds at most 4 direct connections, alongside the app engine's 10 and one lock connection per active turn or resume (from the separate `NullPool` lock engine, opened on acquire and closed on release; it adds one connect round trip, about 10 to 50 ms on a warm compute). The per-IP limits are counts per hour and per day, not a concurrency cap. Lock connections are opened only after those limits pass, and each lives only for its turn. At demo traffic (one VM, at most a few concurrent chats) the total stays far under Neon's limit for one instance (ADR-0004). Neon scaling to zero drops idle connections, and `check=AsyncConnectionPool.check_connection` replaces them on checkout. The pool opens without waiting, so startup never blocks on a cold compute. ([psycopg pool](https://www.psycopg.org/psycopg3/docs/advanced/pool.html))
- **Lock leaks and pool deadlock.** A session advisory lock on a pooled connection would outlive its turn if the connection went back to the pool still holding it. Lock connections taken from the app pool could also starve the queries of the turns holding them. Mitigation: a separate `NullPool` lock engine, so closing a lock connection always ends its session and frees the lock. Release runs in the stream's `finally` and in the response's background task (idempotent), and the connection is invalidated if the unlock fails. If both are skipped, `idle_session_timeout = 10min` makes Postgres end the session. The no-deadlock and leaked-lock tests are in AC30.
- **Deploy before merge.** The deploy does not run migrations or `setup()`, and an `app.env` without `CHECKPOINT_DATABASE_URL` fails the new `deploy.sh` key check. The runbook's "Migrations before merge" section is therefore run from the laptop before the merge:
  1. `alembic upgrade head` (0005, then 0006) against production with the owner URL.
  2. `python -m supportops.graph.setup` against production with the owner URL.
  3. Add `CHECKPOINT_DATABASE_URL` (app role, direct host) to `/etc/supportops/app.env` on the VM.
  4. Copy the new `deploy/deploy.sh` to the VM and compare `sha256sum deploy/deploy.sh` locally with `sha256sum` on the VM.
  5. Then merge.
- **Checkpoint growth.** It is estimated above at single-digit MB for the demo. Size is checked by hand (`pg_total_relation_size`) in the runbook until M7's pruning job.
- **RAM.** LangGraph is already installed. It loads in the lifespan, which adds tens of MB at most. The 2 GiB container cap and the CI image smokes stay the gate. The smokes now run with `CHECKPOINT_DATABASE_URL` set, so the pool and the compiled graph are part of what they measure.
- **Windows.** `psycopg_pool` and `AsyncPostgresSaver` need the Selector loop, which the app, tests and eval already use (`supportops.eventloop`).
- **Schedule.** Phase A+B must be done by 2026-12-28 evening. Otherwise the refund edge stays on `refund_fallback`, and 0006 and phase C/D move to a follow-up spec.
- **M3 test compatibility after phase B.** Every question gains a classifier call, so tests that count every `llm_calls` row or every pool reservation change (Q1).

## ADRs needed
- **ADR-0026: Graph runtime and checkpointer connection.** Covers:
  - the separate `CHECKPOINT_DATABASE_URL` and the 2-to-4 `AsyncConnectionPool` settings
  - `setup()` as an owner-role step outside Alembic, with least-privilege grants
  - runtime dependencies passed as `context`, not state
  - streaming via `custom` events
  - the custom `order_tools` executor instead of `ToolNode` (refines ADR-0011)
  - the per-turn LLM call cap
- **ADR-0027: Refund uniqueness, decision-first resume and the conversation lock.** Covers:
  - the partial unique index and the revised rule 5 (replay exception)
  - the decision written in its own transaction before the resume
  - the session advisory lock on a separate `NullPool` engine, and the loser responses
  - resume finishing a dangling step and then the interrupt in one call
  - "finished" read from the checkpoint
  - idempotent nodes and `completed_at`
  - the retry semantics
- **ADR-0012 revision (Revised line):** the optional `demo_customer_id` claim, admin token expiry tied to the customer, and the scope table. This is a change to the session token contract, so it belongs in the auth ADR rather than only in the spec.
- **Decided (author):** the ADRs are written during the build, not now. `/tasks` makes ADR-0026 a phase A task, and ADR-0027 plus the ADR-0012 revision phase C tasks.

## Open questions
- **Q1** How M3 chat tests are handled once phase B adds a classifier call to every question. **Decided:** AC1 is asserted at the end of phase A. In phase B, the test support's default classifier is a fake that answers `question` on its own fake pool, so the answer-pool assertions hold. Only the tests that count every `llm_calls` row get a `role = 'answer'` filter, recorded in `tasks.md` as a spec-approved change. No test-only routing in production code.
- **Q2** Which models serve the classifier and `collect_details`. **Decided:** the same chain and pools, starting at the smallest Groq model (`openai/gpt-oss-20b`) with fall-through to Gemini. The agent and answer roles keep the full chain from the primary, which leaves the primary model's daily requests for answers and tool use.
- **Q3** What happens to a refund reason over 500 characters. **Decided:** code truncates it to 500 characters before storing. Tests check that the stored and displayed reason never exceeds 500. The 422 applies only to the admin's decision reason.
- **Q4** Whether `human` or `complaint` escapes a pending refund. **Decided:** yes. `human` and `complaint` win and clear `pending_action`. Every other intent stays `refund` while `pending_action` is set (R22).
