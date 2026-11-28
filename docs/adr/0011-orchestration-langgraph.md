# ADR-0011: LangGraph StateGraph with a Postgres checkpointer for the conversation workflow

- **Status:** Accepted
- **Date:** 2026-11-28
- **Revised:** 2026-11-28 (verification review: ownership guard before any read or resume of graph state)

## Context

The brief requires a workflow that:

- works out intent (question, order issue, refund, complaint)
- routes to the right handler
- **pauses and resumes** around human approval
- hands off to a human

Approval must be enforced in code, not only in prompts. Conversations must survive restarts and Render sleeps.

## Options considered

1. **Explicit LangGraph `StateGraph` + `AsyncPostgresSaver`.** Every node and edge is visible. `interrupt()` and `Command(resume=...)` give durable pause and resume.
2. **LangChain `create_agent` prebuilt.** Fast to start, but routing and approval logic end up hidden inside one agent loop.

## Decision

Use an **explicit LangGraph graph** with `AsyncPostgresSaver`, where `thread_id = conversation_id`.

```mermaid
flowchart TD
    START([user message]) --> IG[input_guard]
    IG -->|blocked| OG
    IG --> CI[classify_intent]
    CI -->|question| RAG[rag_answer: retrieve, rerank, answer, citation check]
    CI -->|order| OA[order_agent: ToolNode loop, lookup/list orders]
    CI -->|refund| CD[collect_details]
    CI -->|complaint / other| ESC[escalate: create ticket with transcript]
    CD --> RP[check_refund_policy: plain Python rules]
    RP -->|not eligible| OG
    RP -->|eligible| AG[approval_gate: interrupt]
    AG -->|admin approves, Command resume| EX[execute_mock_refund: re-reads approval row]
    AG -->|admin rejects| OG
    EX --> NO[notify_outcome]
    NO --> OG
    RAG -->|no grounded answer| ESC
    RAG --> OG
    OA --> OG
    ESC --> OG
    OG[output_guard] --> END([stream to client])
```

**State** is a `TypedDict` with: `messages` (`add_messages` reducer), `tenant_id`, `customer_id`, `intent`, `retrieved`, `citations`, `pending_action` and `approval_id`. `tenant_id` and `customer_id` come from the authenticated session, never from the LLM.

**LangGraph's job:**
- the state graph, conditional edges and the `ToolNode` loop
- `interrupt()` and `Command(resume=...)`
- the checkpointer
- streaming via `astream`

**LangChain's job:**
- the chat-model interface (ADR-0008)
- `@tool` definitions, with tenant and customer injected via state or config
- `with_structured_output` for classification
- loaders and text splitters for ingestion
- a `BaseRetriever` wrapper over our SQL (ADR-0005)
- the Langfuse callback (ADR-0019)

Not used: LangChain vector stores, chains, or prebuilt agents for the main flow.

**Approval enforcement in code:**
- The LLM's `request_refund` tool only creates a `pending` approval row; there is no "execute refund" tool.
- The admin endpoint records the decision (admin ID, timestamp) and then resumes the thread.
- `execute_mock_refund` re-reads the row and refuses unless it is `approved` with an admin ID.
- Nodes re-run from the start on resume, so anything before `interrupt()` must be idempotent.

**Ownership guard before any read or resume of graph state:**

LangGraph's checkpoint tables are owned by the library and have **no `tenant_id` column**, so row-level security (ADR-0013) cannot protect them. Anyone holding a `thread_id` could read or resume that conversation. Isolation for graph state therefore depends on checking ownership **before** the checkpointer is touched.

- **One helper, used everywhere:** `load_owned_conversation(principal, conversation_id)` loads the row from `conversations`, a table that RLS does cover.
  - **Customers** require `tenant_id = principal.tenant_id AND customer_id = principal.user_id`.
  - **Admins** require `tenant_id = principal.tenant_id` and `role = admin`.
  - If no row is found, it raises 404. That covers both "doesn't exist" and "not yours", so nothing leaks.
- **It applies to every endpoint or function that reads or resumes graph state**, including:
  - customer chat: `POST /chat/{conversation_id}/messages` (stream)
  - customer conversation history and transcript reads
  - the admin conversation view and transcript
  - admin approve/reject (resume)
  - any `graph.aget_state` / `aget_state_history` call, such as debug or status endpoints
  - background jobs that touch a thread, such as checkpoint pruning, which runs per tenant
- **Approve/reject specifics:**
  - Load the `approvals` row by ID under RLS. Require `status = pending`, then call `load_owned_conversation` for `approval.conversation_id`.
  - Resume with `thread_id = approval.conversation_id` from the database row, **never** from the request body.
- **No direct checkpointer access:** the graph runner is the only module that calls the checkpointer, and its functions take a verified `OwnedConversation`, not a raw ID. A raw `thread_id` therefore can't reach the checkpointer without the check. A lint/test rule flags imports of the checkpointer outside that module.
- `thread_id`s are random UUIDs. That is defence in depth, not the control.

## Consequences and tradeoffs

- **Checkpoint growth:** LangGraph writes a checkpoint per step, which threatens Neon's 1 GB. A periodic job (ADR-0006) keeps only the latest N checkpoints per thread.
- More code than a prebuilt agent. In return, every routing decision is testable with a fake model (ADR-0021).
- The LangGraph API changes quickly (recent `stream_events` v3 style), so pin versions and check signatures against current docs.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Open source; state lives in Neon. |
| CPU / Windows laptop | No extra services. |
| Hiring signal | LangGraph + human-in-the-loop is core agentic-engineering material. |
| Explainable | The diagram above *is* the system. |

## Revisit when

A major LangGraph version changes the interrupt or checkpointer semantics.

## Sources

- https://docs.langchain.com/oss/python/langgraph/interrupts
- https://docs.langchain.com/oss/python/langgraph/human-in-the-loop
- https://pypi.org/project/langgraph-checkpoint-postgres
- https://releasebot.io/updates/langchain-ai/langgraph
