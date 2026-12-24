# ADR-0019: Langfuse Cloud for traces; own tables for the admin dashboard

- **Status:** Accepted. Langfuse over LangSmith confirmed by the author 2026-11-28.
- **Date:** 2026-11-28
- **Revised:** 2026-12-22 (M3, spec 04): Langfuse moves to M7 (the author's sprint cut); M3 has no tracing. `llm_calls` (built in M3) already records every answer call's model, tokens, latency, fallback and status for the dashboard, which never reads Langfuse.

## Context

The admin must be able to monitor conversations, tool calls, approvals, cost and response time. Developers need LLM traces to debug the graph. Self-hosted tracing stacks are too heavy for the laptop.

## Options considered

1. **Langfuse Cloud Hobby.** 50k units a month, 30-day retention, 2 users, no card. Open source, with a LangChain/LangGraph callback. Self-hosting needs ClickHouse, Redis and S3, too heavy here.
2. **LangSmith Developer.** 5k base traces a month, about 14-day retention, 1 seat. Native to LangChain, with more name recognition at LangChain-heavy companies.

## Decision

- Use **Langfuse Cloud** for developer traces, eval runs and scores.
- **The admin dashboard reads our own tables, never Langfuse:**
  - `llm_calls` (provider, model, tokens, cost estimate, latency)
  - `tool_calls`
  - `approvals`
  - `conversations` and `messages`
- PII is masked before traces are sent (ADR-0016).
- Production traces are sampled to save units; dev and eval runs send full traces.

## Consequences and tradeoffs

- One chat turn can use 10-20 units, so 50k units is only about 3k turns a month, which is why production is sampled.
- Two sources of telemetry, but each has one clear purpose.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Hobby tier, no card. |
| CPU / Windows laptop | Hosted, nothing local. |
| Hiring signal | LLM observability is expected in production AI. |
| Explainable | "Traces for engineers, tables for the product." |

## Revisit when

The free units run out regularly, or you choose LangSmith for the signal.

## Sources

- https://langfuse.com/pricing
- https://docs.langchain.com/langsmith/pricing-faq
