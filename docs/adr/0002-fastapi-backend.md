# ADR-0002: FastAPI for the backend API

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

The backend has to:

- stream chat responses
- call LLMs and the database concurrently (I/O-bound)
- expose admin endpoints for documents, approvals and monitoring
- validate every input strictly

The author targets AI/agentic engineer roles, where Python is the expected language.

## Options considered

1. **FastAPI.** Async-native, Pydantic v2 validation, SSE support, and automatic OpenAPI docs. Widely listed in AI-engineering job descriptions.
2. **Django + Django Ninja.** Batteries included (admin, ORM, auth). Its sync-first heritage and second set of conventions add surface area to explain.

## Decision

Use **FastAPI**, served by **uvicorn**. Pydantic models define every request and response schema and every tool argument schema.

## Consequences and tradeoffs

- We build auth (ADR-0012), migrations (Alembic) and the admin views ourselves. That is more code, but all of it is explainable.
- One async event loop serves both HTTP and the in-process job worker (ADR-0006).
- **Windows pitfall:** psycopg's async mode needs a Selector event loop, not the Windows default Proactor loop. The app entrypoint must set this explicitly, and a smoke test covers it.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Open source. |
| CPU / Windows laptop | Lightweight; one uvicorn process. |
| Hiring signal | De facto standard for Python AI services. |
| Explainable | Explicit dependency injection and typed schemas. |

## Revisit when

We need features that only Django provides cheaply, such as a full CRUD admin for many models.

## Sources

- https://render.com/hosting/fastapi
