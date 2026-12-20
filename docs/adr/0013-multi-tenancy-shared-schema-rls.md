# ADR-0013: Shared schema with tenant_id and Postgres row-level security

- **Status:** Accepted
- **Date:** 2026-11-28
- **Revised:** 2026-11-28 (verification review: checkpoint tables sit outside RLS; ownership guard + graph-state isolation tests)
- **Revised:** 2026-12-20 (M1: the policy is `tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid`, so a missing or empty tenant setting matches no rows instead of raising an error.)

## Context

Tenant isolation is a **hard invariant** (brief + CLAUDE.md). It must be verified by an automated test. Customers may see only their own company's data and their own records. A second, tiny tenant exists only to prove isolation.

## Options considered

1. **Shared schema + `tenant_id` column + Postgres row-level security (RLS).** Simple migrations, one connection pool, and the database itself enforces isolation.
2. **Schema per tenant.** Strong separation, but migrations multiply, the connection and `search_path` handling is fiddly, and pgvector indexes are duplicated.

## Decision

Use a **shared schema with defence in depth**:

1. Every tenant-owned table has `tenant_id NOT NULL`, with indexes leading on `tenant_id`.
2. **RLS:**
   - `ENABLE` and `FORCE ROW LEVEL SECURITY` on each table.
   - The policy is `tenant_id = current_setting('app.tenant_id')::uuid`.
   - The app connects as a **non-owner role**, so the policies apply to it.
   - Each request transaction runs `SET LOCAL app.tenant_id = …`, using the value from the JWT (ADR-0012).
3. **Repository layer:** every query also filters by tenant explicitly. Customer-scoped queries such as orders also filter by `customer_id`.
4. **Tools never accept tenant or customer IDs from the LLM.** They're injected from graph state or config (ADR-0011).
5. **Graph state is outside RLS.** LangGraph's checkpoint tables have no `tenant_id`, so RLS can't cover them. Every endpoint or function that reads or resumes graph state must first pass the ownership guard `load_owned_conversation` (defined in ADR-0011). That covers chat streams, history reads, the admin conversation view, approvals and `get_state` calls.
6. **Isolation tests,** written first:
   - Seed two tenants, then assert that every repository function, API endpoint, retriever and tool returns zero cross-tenant rows.
   - A raw-SQL test as the app role proves RLS blocks access even without the application filter.
   - **Graph-state isolation tests:**
     - **Cross-tenant history read:** a tenant-B customer and a tenant-B admin request tenant A's conversation history, transcript and admin conversation view. Every request returns 404, with no messages or state in the body.
     - **Cross-customer history read:** customer A2 reads customer A1's history in the same tenant and gets 404.
     - **Cross-tenant resume:** a tenant-B admin approves or rejects a tenant-A approval and gets 404. Tenant A's latest checkpoint ID is unchanged before and after, and the approval stays `pending`.
     - **Cross-customer stream:** customer A2 posts to customer A1's conversation and gets 404. No new checkpoint is written for that thread.
     - **Forged thread:** an approve request with a different conversation ID in its body is ignored; the resume uses the approval row's `conversation_id`.
     - **Guard coverage:** a test enumerates the API routes that touch graph state and asserts that each one calls the ownership guard, so new endpoints can't skip it.

## Consequences and tradeoffs

- Migrations must remember policies for every new table. A test asserts that every table with `tenant_id` has RLS forced.
- Background jobs must also set `app.tenant_id` per job.
- `SET LOCAL` needs a transaction and doesn't carry over through a transaction-mode pooler outside one, so the code is careful about session vs transaction scope.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Built-in Postgres features. |
| CPU / Windows laptop | No extra cost. |
| Hiring signal | RLS-based multi-tenancy is a standout talking point. |
| Explainable | "The app filters, and the database refuses anyway." |

## Revisit when

A tenant needs physical separation, such as a dedicated database for compliance (out of scope).

## Sources

- PostgreSQL row-level security documentation (checked at implementation).
