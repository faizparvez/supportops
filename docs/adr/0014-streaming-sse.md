# ADR-0014: Server-Sent Events for chat streaming

- **Status:** Accepted
- **Date:** 2026-11-28
- **Revised:** 2026-12-22 (M3, spec 04 Q1): a `replace` event is added. Tokens stream as they arrive; the citation check runs when the answer is complete, and if it fails one `replace` event carries the abstain message, which the SPA swaps in (only that text is saved). The SPA shows "Checking sources..." while the stream is open and citation chips only after `done`. M3's order is tokens → (citations | one `replace`) → `suggestions` → `done`, or one `error`. The stream is a `POST` read with `fetch` and a `ReadableStream` (`frontend/src/lib/sse.ts`), served with `X-Accel-Buffering: no` and a 15-second ping.

## Context

The customer chat streams answers token by token, along with citations, tool activity, approval status and suggested-question buttons. Traffic is overwhelmingly server→client.

## Options considered

1. **SSE.** Plain HTTP, works through proxies and on Render, and is simple to reason about. `sse-starlette` on the server.
2. **WebSockets.** Bidirectional, but needs connection lifecycle management. More complex than chat needs.

## Decision

Use **SSE**:

- `POST /chat/{conversation_id}/messages` returns `text/event-stream`. It is driven by LangGraph `astream(stream_mode=["messages", "updates", "custom"])`.
- **Typed events:** `token`, `citation`, `tool_call`, `awaiting_approval`, `suggestions`, `error`, `done`.
- The SPA reads the stream with `fetch` + `ReadableStream`, because `EventSource` can't send a POST body.
- When an admin decision resumes a paused conversation, the customer's client picks up the outcome on its next poll or reconnect. A status endpoint lists the pending approval.

## Consequences and tradeoffs

- No server-initiated push outside an open request. The approval outcome is delivered on reconnect or poll, which is fine for the demo.
- Heartbeat comments keep idle connections alive through proxies.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | No extra infrastructure. |
| CPU / Windows laptop | Negligible. |
| Hiring signal | Streaming UX is expected in LLM apps. |
| Explainable | "One HTTP response that keeps sending typed events." |

## Revisit when

We need real-time bidirectional features, such as live agent takeover.

## Sources

- https://docs.langchain.com/oss/python/langgraph/interrupts (streaming + interrupt flow)
