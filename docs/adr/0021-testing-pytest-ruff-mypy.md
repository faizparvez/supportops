# ADR-0021: pytest, ruff and mypy for the backend; Vitest for the frontend

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

CLAUDE.md requires tests first for tenant isolation, approvals and guardrails. LLM calls must not make tests flaky or burn quota.

## Options considered

1. **pytest + pytest-asyncio + httpx `AsyncClient`**, with LangChain's `GenericFakeChatModel` for deterministic graph tests and a real Postgres for database tests.
2. **unittest.** It's in the standard library, but weaker fixtures and async ergonomics.

## Decision

**Backend:**

- **pytest** with async support.
- Test layers:
  - **unit:** pure logic such as refund policy rules, RRF and maskers
  - **integration:** real Postgres (a Neon `test` branch locally, a service container in CI)
  - **graph:** a fake chat model scripts LLM outputs to drive each route, the interrupt and resume
- **ruff** for lint and format, **mypy** for types (strict on core modules).

**Frontend:**

- **Vitest** for units, ESLint and `tsc --noEmit`.
- One **Playwright** smoke test later.

**Rule:** no real LLM calls in the default test run. Real-model checks live in the eval harness (ADR-0020).

## Consequences and tradeoffs

- Integration tests need database access. Locally that's a Neon branch, so tests need network.
- The fake-model scripts must be kept in sync with prompt and output schemas.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Open source. |
| CPU / Windows laptop | Fast, no Docker locally. |
| Hiring signal | Testing agentic flows deterministically is rare and valued. |
| Explainable | Standard tools. |

## Revisit when

- The test suite gets slow enough to need parallelisation (pytest-xdist).
- `typescript-eslint` supports TypeScript 7 (see the scaffold note below).

## Scaffold note (2026-11-29, M0a)

The Vite template now ships TypeScript 7 (the native Go compiler) with **oxlint** instead of ESLint. `typescript-eslint` 8.74 only supports TypeScript `<6.1`, so we **pin TypeScript `~6.0`** and keep ESLint as decided above. The alternative was to accept TS 7 and replace ESLint with oxlint. We rejected that for now because it gives up typed lint rules and the React hooks plugin's full rule set. Revisit when `typescript-eslint` supports TS 7, or if oxlint reaches rule parity.

## Sources

- https://docs.langchain.com/oss/python/langgraph/interrupts
