# ADR-0008: LangChain chat-model interface as the provider abstraction

- **Status:** Accepted
- **Date:** 2026-11-28
- **Revised:** 2026-12-22 (M3, spec 04): no `init_chat_model` and no `langchain` package. `llm/factory.py` builds `ChatGroq` and `ChatGoogleGenerativeAI` directly (provider packages imported inside the function), wraps each in a `BudgetedModel` (a `Runnable` that reserves in that model's daily pool, streams, and settles or releases), and joins the wrappers with `.with_fallbacks()`. A full pool raises before any request, so the chain skips to the next model; a provider error after the first chunk is not retried. `get_model(role)` keeps the interface this ADR chose.

## Context

CLAUDE.md requires LLMs to sit "behind a provider abstraction (swappable, never hardcoded to one vendor)". The graph needs tool calling, structured output, streaming and tracing callbacks, with the same behaviour regardless of vendor.

## Options considered

1. **LangChain `BaseChatModel` interface** (`init_chat_model`, `.with_fallbacks()`, `.bind_tools()`, `.with_structured_output()`) behind our own small `llm.get_model(role)` factory. It is already a transitive dependency of LangGraph, and tracing integrates natively.
2. **LiteLLM.** An OpenAI-style unified API across many providers. But it is a second abstraction layer next to LangChain's, with separate callback and tracing wiring.

## Decision

Use **LangChain's chat-model interface**:

- A module `llm/registry.py` maps **roles** (`router`, `answer`, `judge`) to an ordered list of `(provider, model_id)` entries taken from settings.
- `get_model(role)` returns the primary model wrapped with `.with_fallbacks([...])`.
- Every LLM call goes through this factory, which also records tokens, latency and cost into `llm_calls` (ADR-0019).

## Consequences and tradeoffs

- Swapping vendors is a config change.
- The provider packages we depend on (`langchain-groq`, `langchain-google-genai`) need checking for cp313 wheels.
- We lose LiteLLM's very broad provider list, which we don't need.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Open source. |
| CPU / Windows laptop | Pure Python. |
| Hiring signal | Uses the LangChain ecosystem as intended. |
| Explainable | One factory, one interface, roles in config. |

## Revisit when

LangChain's interface blocks a needed provider feature.

## Sources

- https://docs.langchain.com/oss/python/langgraph/interrupts
