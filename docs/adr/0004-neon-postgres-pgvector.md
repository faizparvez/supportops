# ADR-0004: Neon Postgres with pgvector as the single datastore

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

We need storage for:

- relational data: tenants, users, orders, tickets, approvals, logs
- vector embeddings for retrieval
- LangGraph checkpoints for pause and resume
- a job queue
- rate-limit counters

CLAUDE.md says to keep local heavy services to about two and to prefer hosted free-tier Postgres over Docker Desktop. Docker Desktop with WSL2 costs 2-4 GB of RAM.

## Options considered

1. **Neon Free.** 100 projects, 1 GB storage per project, 100 CU-hours a month per project. Scales to zero after 5 minutes idle, and branching is useful for dev and test databases.
2. **Supabase Free.** 500 MB per project and 2 active projects. **Projects pause after about a week of inactivity**, which is bad for a public demo.

## Decision

Use **Neon Postgres + pgvector** for everything:

- One project with branches: `main` (demo), `dev` and `test`.
- Driver: **psycopg 3**. It has Windows cp313 wheels and is the same driver the LangGraph checkpointer uses.
- ORM: **SQLAlchemy 2 (async)**, with migrations in **Alembic**.
- The job worker and checkpointer use Neon's **direct (unpooled)** connection string. Short request queries may use the pooled one.

## Consequences and tradeoffs

- **One database to explain, back up and secure.** Tenant isolation via row-level security (RLS) covers every table (ADR-0013).
- The 1 GB cap requires discipline: checkpoint pruning (ADR-0011), small 384-dimension vectors (ADR-0009), and no storing of raw files.
- A cold start after 5 minutes idle adds latency to the first query.
- CI uses a `pgvector/pgvector:pg17` service container instead of Neon (ADR-0022).

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Neon Free, no card needed. |
| CPU / Windows laptop | Zero local database processes. |
| Hiring signal | Postgres + pgvector is the pragmatic production choice. |
| Explainable | "One Postgres for data, vectors, state and queue." |

## Revisit when

Storage nears 1 GB, or Neon changes its free plan.

## Sources

- https://neon.com/docs/introduction/free-tier
- https://neon.com/guides/neon-vs-supabase-free-plan
- https://pypi.org/project/psycopg-binary
