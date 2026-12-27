# ADR-0026: Graph runtime and the checkpointer connection

- **Status:** Accepted
- **Date:** 2026-12-26
- **Refines:** ADR-0011 (the graph, the checkpointer and the ownership guard stay as decided; this records how they are run)

## Context

M4 and M5 turn the one-prompt chat of M3 into a stateful LangGraph graph: intent routing, order tools, escalation and a refund that pauses for an admin. ADR-0011 chose `StateGraph` with a Postgres checkpointer and an ownership guard. It left open how the process connects to Postgres for the checkpointer, who creates the checkpoint tables, what lives in graph state, and how the loop is bounded.

Constraints that shape the answers:

- The checkpoint tables have no `tenant_id` and no RLS, so the only protection is that every path to them goes through the ownership guard (ADR-0011).
- The app role (`supportops_app`) can't create tables, by design (ADR-0004). The owner role runs migrations from the laptop.
- Neon's pooled host breaks session-level state, and the free tier limits connections.
- The model providers are free tiers with daily limits (ADR-0013 and the M3 pools). A loop that calls a model must be bounded.
- The public demo must stay explainable: the author has to be able to defend every part.

## Options considered

1. **Reuse the API's SQLAlchemy engine for the checkpointer.** One pool, nothing new to configure. But `AsyncPostgresSaver` wants a psycopg connection in autocommit mode with dict rows and no prepared statements, which are not the settings the API's engine needs.
2. **A separate small psycopg pool for the checkpointer, with its own URL.** One more setting and up to four more connections, but each side keeps the settings it needs, and the checkpointer's connection count is easy to reason about.

## Decision

**Connection.** `CHECKPOINT_DATABASE_URL` is the app role on the **direct** (non-pooled) Neon host, read into `Settings.checkpoint_database_url`. `graph/runner.py` opens one `psycopg_pool.AsyncConnectionPool` from it: `min_size=2`, `max_size=4`, `autocommit=True`, `prepare_threshold=0`, `row_factory=dict_row`, `check=AsyncConnectionPool.check_connection`, opened with `wait=False` so a cold Neon compute never blocks startup. When the URL is unset the runner is `None` and chat answers 503 "Chat is not configured", the same as a missing Groq key.

**Setup is outside Alembic.** The table definitions belong to `langgraph-checkpoint-postgres` and change with its versions, so `AsyncPostgresSaver.setup()` stays the single source of truth for them. `python -m supportops.graph.setup` runs it as the **owner** role, then `GRANT SELECT, INSERT, UPDATE, DELETE` on `checkpoints`, `checkpoint_blobs` and `checkpoint_writes` to `supportops_app` and `REVOKE ALL` on `checkpoint_migrations`. The app role can read and write checkpoints but can't `TRUNCATE`, alter or drop them, and can't touch the migration bookkeeping. It is idempotent, and runs after `alembic upgrade head` in the runbook, the `migrated` test fixture, the eval reset and CI. After a library upgrade it is run again.

**One module owns the checkpointer.** Only `graph/runner.py` imports `langgraph.checkpoint`. Its public methods take an `OwnedConversation`, which only the ownership guard builds. `delete_threads(ids)` is the one method that takes raw ids, and only `demo/cleanup.py` calls it. A unit test enforces all three facts with an AST scan (one documented exception: the M0b memory spike builds a saver on a throwaway connection and reads no conversation).

**Runtime dependencies are `context`, not state.** The engine, the model chains, the clock and the caller go in `TurnContext`, passed as `context=` to each invocation. State holds only plain serializable values, because the checkpointer writes the whole state to Postgres and must never restore a live object from it.

**Streaming uses LangGraph's `custom` stream mode.** Nodes send our own typed events with `runtime.stream_writer`, and the runner forwards them as SSE. The M3 event types are unchanged, so the SPA does not change for phase A.

**Our own tool executor, not `ToolNode`.** The order tools take a customer scope from graph state, not from the model. A tool executor we write (`order_tools`) validates the business arguments, drops any `tenant_id` or `customer_id` the model supplied, injects the scope from state, logs one `tool_calls` row and emits a `tool_call` event. This refines ADR-0011, which named `ToolNode`: the injection rule is what must be provable, and a 40-line function can be tested for it directly. `request_refund` is plain code, never a model tool.

**A per-turn cap on model calls.** `TurnContext.calls` is a `CallCounter` with `CHAT_MAX_LLM_CALLS_PER_TURN` (default 4, at most 4). Every node takes one before calling a model, and a turn that hits the cap ends with a fixed message. The order loop can't run away, and a turn's worst-case spend is known.

### Measured caps

Measured on 2026-12-26 with `scripts/smoke_llm_chain.py --structured`: one real `openai/gpt-oss-20b` call per role at reasoning effort `low` and no output cap, using `json_schema` structured output with `include_raw`. Groq counts reasoning tokens in `completion_tokens`, so these are the totals the cap must cover.

| Role | `completion_tokens` | `finish_reason` | Schema parsed | `ROLE_MAX_OUTPUT` |
| --- | --- | --- | --- | --- |
| `classifier` | 23 | `stop` | yes | 300 |
| `collect_details` | 42 | `stop` | yes | 600 |

The caps are well above the measurement (the "2x, rounded up" rule first gave 100 each and was rejected). The measurement is one short message per role, so it is a floor. `collect_details` echoes the customer's reason into its JSON, and a message can be 1000 characters (about 340 tokens), plus reasoning tokens on top, so it gets 600. The classifier outputs one word but its reasoning varies, so it gets 300. The reservation estimate adds the cap to the prompt, so a higher cap reserves more of the free-tier pool per call; that is accepted for fewer truncated calls. Truncation is still safe: a truncated or unparsed result raises `StructuredOutputFailed` and the chain falls through to the next model (design E4). If `llm_calls` later shows frequent fall-through for these two roles, raise the caps again.

## Consequences and tradeoffs

- Two pools: the API's engine (up to 10 connections) and the checkpoint pool (up to 4), plus one lock connection per active turn once phase C lands (ADR-0027). Far under Neon's limit at demo traffic.
- One more setting, one more deploy step (`setup()` before the merge), and one more key the deploy script requires. A missed `setup()` shows as a failing turn, not a silent gap.
- The checkpoint tables are outside RLS and outside Alembic, so a schema change from a library upgrade is not visible in a migration diff. The runbook says to rerun `setup()` on any upgrade of `langgraph-checkpoint-postgres`.
- LangGraph loads when the runner opens in the lifespan, adding tens of MB. The CI image smokes now run with `CHECKPOINT_DATABASE_URL` set, so the 2 GiB gate measures it.
- `order_tools` is code we maintain instead of a library component.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free to build and run | No new service or package: the same Neon Postgres, four more connections at most |
| CPU-only 16 GB Windows laptop | The pool needs the selector loop the app already uses; no background services |
| Tenant isolation is a hard invariant | One importer of the checkpointer, guard-typed methods, an AST test, least-privilege grants |
| Safety rules in code, not prompts | Tool scope injected from state; the call cap is a counter, not an instruction |
| Explainable in an interview | One module, one setup command, one rule per bullet above |

## Revisit when

- `langgraph-checkpoint-postgres` changes its table layout or connection requirements.
- Neon's connection limit or the pooled host's behaviour changes (the direct-host requirement could relax).
- M7 adds checkpoint pruning, which may move the cleanup work off `delete_threads`.

## Sources

- [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence)
- [LangGraph graph API: runtime context](https://docs.langchain.com/oss/python/langgraph/graph-api)
- [AsyncPostgresSaver reference](https://reference.langchain.com/python/langgraph.checkpoint.postgres/aio/AsyncPostgresSaver)
- [psycopg connection pools](https://www.psycopg.org/psycopg3/docs/advanced/pool.html)
