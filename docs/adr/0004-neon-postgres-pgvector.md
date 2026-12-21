# ADR-0004: Neon Postgres with pgvector as the single datastore

- **Status:** Accepted
- **Date:** 2026-11-28
- **Revised:** 2026-12-13 (M0a: every connection, app requests included, uses Neon's **direct** endpoint; the pooled endpoint is not used. See "Direct endpoint only" below.)
- **Revised:** 2026-12-21 (M2, spec 03: uploaded files are stored in Postgres, `documents.content bytea`, at most about 2 MB each, but only until the document reaches a final state. The fenced `indexed` or `failed` transaction sets the bytes to NULL, so no raw file is kept once it has been processed. The earlier "no storing of raw files" still holds for every finished document.)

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
- All connections use Neon's **direct (unpooled)** connection string: app requests, the job worker, the checkpointer, Alembic and tests (revised 2026-12-13; previously request queries could use the pooled one).

### Direct endpoint only (revised 2026-12-13)

Neon's pooled endpoint (`-pooler` in the hostname) is PgBouncer in **transaction mode**: each transaction may land on a different server connection. We use the direct endpoint for every connection because:

- **Migrations.** Alembic runs DDL and holds a transaction across the whole upgrade. That's safest on a plain session, and Neon's own docs recommend the direct string for schema changes.
- **Tenant context in M1.** RLS reads `current_setting('app.tenant_id')`, set per transaction with `SET LOCAL` (ADR-0013). `SET LOCAL` does survive transaction pooling, but a plain `SET` would not: under the pooler it could stay on a server connection and reach another tenant's request. On a direct connection, setting behaviour is ordinary Postgres, so the isolation tests check the same thing production runs.
- **One behaviour everywhere.** CI's `pgvector/pgvector:pg17` container has no pooler. Using the direct endpoint keeps dev, test, CI and the demo identical.
- **We already pool.** SQLAlchemy keeps a small pool (`pool_size=5`, `max_overflow=5`, `pool_pre_ping`), which is plenty for one demo instance. A second pooler would add little.

**Tradeoff:** direct connections count against Neon's connection limit for the compute size. With one app instance and a pool of at most 10, we stay well under it. Revisit if we run several instances.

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

Storage nears 1 GB, Neon changes its free plan, or more than one app instance pushes direct connections toward Neon's limit (then consider the pooled endpoint for request traffic, with a test that no session-level `SET` is used).

## Sources

- https://neon.com/docs/introduction/free-tier
- https://neon.com/docs/connect/connection-pooling
- https://neon.com/guides/neon-vs-supabase-free-plan
- https://pypi.org/project/psycopg-binary
