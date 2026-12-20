# Spec 02: Auth, tenants and tenant isolation (M1 slim)

- **Status:** Approved
- **Branch:** feat/02-m1-auth-tenants-isolation
- **Roadmap milestone:** M1: Auth, tenants and tenant isolation
- **Date:** 2026-12-20

## Overview

This feature lets a visitor enter the Veloura Outfitters demo with one click, as a customer or an admin. A customer sees their own private copy of the sample orders. It also adds a second, small tenant (a project-management app) and proves that neither tenant can see the other's data. Isolation is enforced twice: every query filters by tenant and customer, and Postgres row-level security (RLS) refuses other tenants' rows even if a filter is missing. It's needed now because every later milestone (documents, chat, refunds) stores tenant data on this foundation. This is one spec by author decision for the sprint; it isn't split.

### Differences from the existing docs

The author's request wins over the docs below. R38 covers the doc updates.

| Doc | Says | This spec |
|---|---|---|
| Roadmap M1 | Migrations include `conversations` and `messages` | Both move to M3. M1's demo-isolation tests cover users, orders and order items only |
| Roadmap M1 | Cleanup is scheduled once M2's worker exists | Cleanup runs from M1 as a lifespan asyncio task |
| ADR-0012 | `SameSite=None; Secure`, cross-origin SPA | `SameSite=Lax`, same-origin SPA. A new ADR supersedes the cookie section |
| ADR-0003, ADR-0023, architecture §1, roadmap M9 | SPA on Cloudflare Pages, calling the API cross-origin | FastAPI serves the SPA at launch. The new ADR must also name these lines |
| ADR-0013, architecture §2 | Policy is `tenant_id = current_setting('app.tenant_id')::uuid` | The policy must also handle a missing or empty setting (R6) |
| Architecture §2 | `users` has no `can_upload` column | The column is added (R2) |
| ADR-0018 | Per-IP limits use the `rate_counters` table | The demo cap is counted on `users` (R30). `rate_counters` stays planned for the general limits |

## Depends on

- **M0a and M0b (done):** app factory and lifespan (`main.py`), `Settings` (`config.py`), async engine (`db/engine.py`), Alembic baseline `0001`, CI with a `pgvector/pgvector:pg17` service, the container smoke test (`scripts/smoke_container.sh`) and the Render deploy.
- **Database roles on Neon, created by the author before the migration runs.** The `dev` and `test` branches need the app role now; `prod` gets it in the Oracle deploy feature (R46). It must be created **with SQL**: roles made in the Neon Console or API join `neon_superuser`, which includes `BYPASSRLS` ([Neon: roles](https://neon.com/docs/manage/roles)), and would skip every policy.
- **ADR-0012, ADR-0013, ADR-0018**, and the new ADR written during this feature (R37).

## User stories

- As a demo visitor, I want to enter as a customer with one click, so that I can try the product without signing up.
- As a demo customer, I want to see only my own orders, so that another visitor can't see or change what I see.
- As a demo visitor, I want to enter as a Veloura admin with one click, so that I can later see the admin side without being able to upload anything.
- As a business using the platform, I want the database itself to refuse other companies' queries, so that one coding mistake can't leak my data.
- As the author, I want a cross-tenant leak count in CI, so that I can show in an interview that isolation is tested on every change.

## Requirements

**Schema**

- **R1** Migrations shall create exactly four tables: `tenants`, `users`, `orders` and `order_items`. `downgrade` shall remove them.
- **R2** The columns shall follow architecture §2, with these additions:
  - `users.can_upload boolean NOT NULL DEFAULT false`
  - `users.password_hash` is nullable, because demo users have no password
  - `users.created_at`
  - `users.ip_hash`, nullable, set only for demo customers (R30, R31)
- **R3** `users`, `orders` and `order_items` shall have `tenant_id uuid NOT NULL`, and their lookup indexes shall lead on `tenant_id`.
- **R4** Foreign keys shall prevent cross-tenant links: an order's customer and an order item's order must belong to the same tenant as the row itself, using composite foreign keys `(tenant_id, customer_id) -> users(tenant_id, id)` and `(tenant_id, order_id) -> orders(tenant_id, id)`, with `UNIQUE (tenant_id, id)` on the parent tables. RLS can't do this, because foreign-key checks bypass it ([PostgreSQL 17: row security](https://www.postgresql.org/docs/17/ddl-rowsecurity.html)).
- **R5** Deleting a `users` row shall delete that user's orders and order items through `ON DELETE CASCADE`.

**Row-level security and roles**

- **R6** Each table with `tenant_id` shall have RLS `ENABLE`d and `FORCE`d, with a policy covering reads and writes (`USING` and `WITH CHECK`). With `app.tenant_id` missing or empty, a query shall return zero rows and an insert shall be refused. A read shall not raise a cast error: after a transaction-local setting ends, a reused connection can hold an empty string, which isn't a valid `uuid`.
- **R7** `tenants` has no `tenant_id` and no RLS, so it can be read before a tenant is known. The app role shall have only `SELECT` on it.
- **R8** The app role shall not own any table and shall not have `SUPERUSER`, `BYPASSRLS`, `CREATEDB` or `CREATEROLE`. The migration shall grant it only the table privileges it needs. If the role is missing, or has `SUPERUSER` or `BYPASSRLS`, the migration shall fail with a message that says how to fix it.
- **R9** Migrations and the seeder shall use the owner URL, `DATABASE_URL`. The running API, including `/health`, the cleanup task and the spike's database step, shall use only `APP_DATABASE_URL`. If `APP_DATABASE_URL` is blank, `/health` shall report `not_configured`; the API shall never fall back to `DATABASE_URL`.
- **R10** Each transaction that touches tenant data shall first run `set_config('app.tenant_id', <tenant id>, true)`. The value shall come from the verified `Principal`. The exceptions are listed in R11.
- **R11** Code that runs without a `Principal` shall get its tenant ID from the `tenants` table, then set it as in R10. This applies to demo login, the seeder, TTL cleanup (R33) and password login (R44).
- **R12** No code shall use a session-level `SET`, or `set_config` with `false`. Tenant context shall not survive the end of a transaction on a reused connection. This matters on the direct endpoint too, because SQLAlchemy's own pool reuses connections.

**Repositories**

- **R13** Every repository function that reads or writes tenant data shall take the tenant ID and filter by it explicitly. Functions for customer-owned data (orders, order items) shall also filter by customer ID.

**Authentication and authorisation**

- **R14** Passwords shall be hashed with argon2 through `pwdlib`. Plain passwords shall never be stored or logged.
- **R15** Sessions shall be HS256 JWTs (PyJWT) with at least `sub`, `tenant_id`, `role`, `iat` and `exp`. Decoding shall accept only HS256 and shall require `exp`. The lifetime is a setting (default 24 hours). A demo customer's token shall never outlive their `expires_at`.
- **R16** The JWT shall be sent in an `httpOnly`, `SameSite=Lax` cookie with `Path=/` and no `Domain`. It shall be `Secure` whenever `APP_ENV` isn't `development`. It shall never appear in a response body. Integration tests use an https base URL (e.g. `https://test`) so `Secure` cookies round-trip; AC13 checks `Secure` for `APP_ENV=production` and `test`.
- **R17** A dependency shall turn a valid cookie into `Principal(tenant_id, user_id, role)`. A missing, expired, tampered or malformed token shall give 401 with the same body in each case.
- **R18** Role guards shall return 403 when an authenticated user has the wrong role.
- **R19** A `can_upload` guard shall return 403 unless the user is an admin whose `users` row has `can_upload = true`. It shall read the row on each call, so a change takes effect at once. M1 exercises the role and upload guards through **test-only** routes that aren't mounted by `create_app()`. M2's upload routes will use the same guard.
- **R44** `POST /auth/login` shall take a tenant slug, email and password, and set the same session cookie as demo login. The slug shall find the tenant in `tenants` before the RLS-protected user lookup. An unknown slug, an unknown email, a wrong password and a user without a password shall all give the same 401, and each shall run one argon2 verification so that timing doesn't reveal which accounts exist. The SPA has no login form.
- **R45** `POST /auth/logout` shall clear the session and CSRF cookies. The JWT itself stays valid until it expires, because server-side revocation is out of scope.
- **R20** Every state-changing request (`POST`, `PUT`, `PATCH`, `DELETE`) shall require a double-submit CSRF token: an `X-CSRF-Token` header matching a cookie readable by the SPA. A missing or wrong token shall give 403.
  - This includes the demo login routes. `GET /auth/csrf` shall issue the token before login.
  - Login shall issue a new token bound to the new session. OWASP advises against unbound tokens ([CSRF cheat sheet](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)).
- **R21** `GET /auth/me` shall return the current user's role, tenant name, `is_demo` and `expires_at`, or 401. If the token is valid but the user row is gone, it shall return 401.
- **R22** `GET /orders` shall return the signed-in customer's orders with their items. An admin shall get 403. The endpoint shall accept no tenant or customer ID.

**Seeder**

- **R23** One documented command shall seed:
  - **Veloura Outfitters:** about 30 sample orders with items, owned by a seeded sample customer, plus a demo admin with `can_upload = false` and no password, and a separate admin with `can_upload = true`, whose password comes from a setting
  - **The PM-app tenant:** its own admin, customers and a few orders

  All names and emails shall be fictional. The seeder shall stop with a clear message, before writing anything, if the admin password setting is missing or shorter than 20 characters. The password needs to be long and random because login has no attempt limit yet.
- **R24** Seeded `placed_at` and `delivered_at` values shall be offsets from the seed time. The set shall include every order status, delivered orders both inside and outside the 30-day refund window, and at least one `final_sale` item, because M5 needs them (architecture §3.4).
- **R25** Running the seeder twice shall not create duplicates and shall not delete demo customers.

**Demo login**

- **R26** When `POST /demo/customer` is called, the system shall do the following in one transaction, then set the session cookie:
  1. create a Veloura customer with `is_demo = true` and `expires_at = now + 24h`
  2. copy the sample orders and items to that customer, with dates relative to the moment of the click, not the original seed time

  If any step fails, no row shall remain. Each call creates a new customer.
- **R27** Copied orders shall keep their sample order numbers (e.g. `VO-10023`), because the roadmap's M4 demo question uses one. Order numbers shall therefore be unique per customer, not per tenant.
- **R28** When `POST /demo/admin` is called, the system shall issue a session for the seeded Veloura demo admin. It shall create no rows.
- **R29** If the Veloura seed data is missing, both demo routes shall return 503 with a generic message. If no database is configured, every route that needs one shall return 503 in the same way.
- **R30** When one client IP exceeds the demo-customer cap, the system shall return 429 with `Retry-After` and create no rows. The cap is a setting (default 5 an hour). The system shall count the `users` rows with the same `ip_hash` created in the last hour, holding a transaction-level lock per IP hash, so the cap holds under concurrent requests and across API restarts.
- **R31** The client IP shall be stored only as a keyed hash (HMAC with a server secret). A plain hash of an IPv4 address can be reversed by trying every address. IPv6 addresses shall be reduced to their /64 prefix first. The raw IP shall not be stored or logged by application code.
- **R32** Forwarded headers shall be ignored unless a setting says how many trusted proxies sit in front of the API (default 0, meaning the socket address is used). With N trusted proxies, the client IP is the Nth `X-Forwarded-For` entry **from the right**, because a client can forge the entries on the left. The design shall account for uvicorn, which trusts these headers from localhost by default ([uvicorn settings](https://uvicorn.dev/settings/)).

**TTL cleanup**

- **R33** A lifespan asyncio task shall delete users with `is_demo = true` and `expires_at` in the past, once after startup and then on an interval setting (`CLEANUP_INTERVAL_MINUTES`, default 360, which is 6 hours). It shall read the tenant IDs from `tenants`, then run one transaction per tenant with that tenant set (R10), so it needs no extra privileges. Related rows go through R5. It shall never delete a user without an `expires_at`.
- **R34** A cleanup failure shall be logged and retried at the next interval. It shall not stop the API, delay startup or affect `/health`. On shutdown the task shall be cancelled before the engine is disposed. With no database configured, it shall not start.

**SPA**

- **R35** The SPA shall have:
  - a login page with two buttons, "Try as customer" and "Try as admin"
  - a "My orders" list showing order number, status, dates, items and total
  - for an admin, a page showing the signed-in role and tenant, with no order list
  - a readable message for 429, for other errors, and for an expired session (which returns to the login page)
- **R36** In development, the browser shall reach the API through the Vite proxy with relative URLs, so it's same-origin. SPA page URLs shall not collide with API paths. Serving the built SPA from FastAPI is launch work, not part of this feature.

**Settings and docs**

- **R37** A new ADR (next free number: 0024) shall supersede ADR-0012's cookie section and name the hosting and cross-origin lines it changes in ADR-0003 and ADR-0023. The ADR index shall list it.
- **R38** The roadmap (M1, M3, M9), the architecture doc, the README, `.env.example`, `render.yaml` and `docs/04-resume-map.md` shall match this spec when the feature lands.
- **R39** Every new setting shall be a typed field in `config.py` and documented in `.env.example`. New code shall not read `os.environ`, and shall read settings from `app.state.settings` rather than adding new `get_settings()` calls. The engine shall be built from the same settings as the app, which closes spec 01's review finding CR4.
- **R40** Outside development, the API shall refuse to start if the JWT secret or the IP-hash secret is missing or shorter than 32 bytes. In development, a missing secret shall be replaced by a random one for that process, with a warning in the log.

- **R46** Render is a throwaway host until the Oracle deploy, so this feature shall leave `prod` unmigrated. The API shall start on Render with `APP_ENV`, `JWT_SECRET` and `IP_HASH_SECRET` set and no database URL. `render.yaml` shall declare the two secrets without values and no longer declare `DATABASE_URL`. The README shall have a "Production database setup" section (create the app role with SQL, migrate, seed), which the Oracle deploy feature will run once.
  - No Render service exists yet, so the Render dashboard steps are N/A; the CI deploy step now skips without the hook secret.

**Tests and CI**

- **R41** Tests for isolation, authorisation and TTL cleanup shall be written, and seen to fail, before the code they cover.
- **R42** CI shall create a non-superuser owner role and the app role, run migrations as the owner, and run the API and the isolation tests as the app role. A superuser bypasses RLS, so tests using the `postgres` role would prove nothing. The container smoke test shall also pass `APP_DATABASE_URL`.
- **R43** CI shall compute a **cross-tenant leak count**: the number of rows or IDs from another tenant returned by any repository function, endpoint or raw SQL probe. It shall print the count and the number of probes in the job summary. CI shall fail if the count isn't 0 or if no probes ran.

## Acceptance criteria

Integration tests run against Postgres as the app role unless stated otherwise.

- [ ] **AC1** (R1, R5) Upgrade to head, downgrade to base and upgrade again succeeds as the owner role. After the upgrade, the only application tables are the four in R1.
- [ ] **AC2** (R3, R6) A catalog query finds every table with a `tenant_id` column and asserts RLS is enabled and forced. The test fails if it finds no tables.
- [ ] **AC3** (R8, R42) A catalog query shows the app role owns no tables and has none of the four attributes in R8. Running the migration with the role missing, or with `BYPASSRLS`, fails with the documented message.
- [ ] **AC4** (R6) With tenant A set, raw SQL without a `WHERE` clause returns only tenant A rows from each RLS table. Inserting a tenant B row is refused, and updating or deleting tenant B rows affects 0 rows.
- [ ] **AC5** (R6, R10, R12) With one connection reused from SQLAlchemy's pool (`pool_size=1`), a transaction for tenant A is followed by one that sets no tenant. The second returns zero rows and raises no error.
- [ ] **AC6** (R4) Inserting, as the owner, an order whose customer belongs to another tenant fails with a foreign-key error. The same holds for an order item and its order.
- [ ] **AC7** (R13) Every repository function, called with tenant A's context and tenant B's IDs, returns or changes zero rows. A test fails if a repository function isn't covered.
- [ ] **AC8** (R13) With RLS bypassed (a superuser connection, CI only), the repository functions still return only the requested tenant's and customer's rows. This proves the explicit filters work on their own.
- [ ] **AC9** (R13, R22) Customer A2 in the same tenant never receives customer A1's orders from a repository function or from `GET /orders`, including when the request adds `customer_id` or `tenant_id` parameters.
- [ ] **AC10** (R7, R9) The app role can read `tenants` but can't insert, update or delete there. With only `DATABASE_URL` set, `/health` reports `not_configured`.
- [ ] **AC11** (R14) A stored hash starts with `$argon2`, verifies the right password and rejects a wrong one.
- [ ] **AC12** (R15, R17) Missing, expired, tampered, `alg=none`, wrong-secret and no-`exp` tokens all give 401 with the same body.
- [ ] **AC13** (R16) The session cookie has `HttpOnly`, `SameSite=lax` and `Path=/`, with no `Domain`. It has `Secure` when `APP_ENV` is `production` or `test`, and not in development. No login response body contains the JWT.
- [ ] **AC14** (R18, R19) On the test-only routes, a customer gets 403 from the admin route. The demo admin gets 403 from the upload route, an admin with `can_upload = true` gets 200, and changing the flag to false gives 403 with the same token. The routes return 404 on a normal `create_app()`.
- [ ] **AC15** (R20) Each state-changing route gives 403 without a CSRF header, with a wrong one, and with a token from an earlier session. It succeeds with the right one. A test walks the app's route list, so a new unprotected route fails it.
- [ ] **AC16** (R21) `GET /auth/me` returns the right role and tenant for a customer and an admin. It gives 401 after the user row is deleted.
- [ ] **AC17** (R22) `GET /orders` gives 401 with no session and 403 for an admin.
- [ ] **AC18** (R23, R24, R25) After seeding twice, there are two tenants and 25 to 35 Veloura sample orders. The order mix in R24 is present, and an existing demo customer is untouched. A test with a fixed clock confirms the dates are offsets from it.
- [ ] **AC19** (R26, R27) Two calls to `POST /demo/customer` create two customers with the same order numbers but no shared order IDs, and each sees only their own. With the clock 40 days after seeding, the copied dates are relative to the click.
- [ ] **AC20** (R15, R26) The demo customer's `expires_at` is 24 hours after the click and the token's `exp` isn't later. A forced failure while copying items leaves no new user or orders.
- [ ] **AC21** (R28, R29) `POST /demo/admin` gives an admin session and the `users` count doesn't change. With no seed data, both demo routes give 503.
- [ ] **AC22** (R30) With the cap at N, request N+1 from one IP gives 429 with `Retry-After` and adds no rows. N+5 concurrent requests create exactly N customers. Another IP isn't affected. The cap still applies to a newly created app instance.
- [ ] **AC23** (R31, R32) With 0 trusted proxies, changing `X-Forwarded-For` doesn't avoid the cap. With 1, the rightmost entry is used and forged entries on the left are ignored. No table or captured log contains the raw IP.
- [ ] **AC24** (R5, R33) After cleanup, an expired demo user and all their orders and items are gone. This holds for expired demo users in both tenants, in one run. An unexpired demo user, the demo admin, the sample customer and the PM tenant are unchanged. The test checks for orphans as a role that bypasses RLS in CI.
- [ ] **AC25** (R34) When a cleanup run raises, the API still serves `/health` and a later run succeeds. Shutdown finishes with no pending-task warning.
- [ ] **AC26** (R35) Vitest tests cover both buttons, the order list, the admin page, the 429 message and the return to login on 401.
- [ ] **AC27** (R36) With both dev servers running, `curl -s http://localhost:5173/health` returns the API's JSON. A search of `frontend/src` finds no hardcoded API origin.
- [ ] **AC28** (R37, R38) ADR-0024 exists and is in the index. The roadmap lists `conversations` and `messages` under M3.
- [ ] **AC29** (R39) A search of `backend/src` finds no `os.environ` or `getenv`. A test finds every `Settings` field in `.env.example`. An app built with custom `Settings` uses that database for `/health`.
- [ ] **AC30** (R40) `Settings` with `APP_ENV=production` and a missing or short secret raises an error that doesn't print the secret. Development starts with a warning.
- [ ] **AC31** (R42, R43) The CI job summary shows the leak count as 0 and a probe count above 0. A self-test feeds the counter a foreign row and confirms that it reports 1.
- [ ] **AC32** (R41) `tasks.md` places each isolation, authorisation and cleanup test task before the code it covers, and `bash scripts/check.sh` passes.
- [ ] **AC33** (R44, R45) The seeded upload admin can log in and gets a session with the right role and tenant. The four failure cases in R44 give 401 with identical bodies, and a test confirms each runs one argon2 verification. After logout, the cookies are cleared and `GET /auth/me` gives 401.
- [ ] **AC34** (R23) With the admin password setting missing or short, the seeder exits with an error and writes no rows.
- [ ] **AC35** (R29, R46) With `APP_ENV=production`, both secrets and no database URL, the app starts, `/health` returns 200 with `db: not_configured`, and the demo and login routes give 503.
- [ ] **AC36** (R46) A test checks that `render.yaml` declares both secrets without values and has no `DATABASE_URL`. Manual `/validate` checklist item: the README has the "Production database setup" section described in R46.

## Security, privacy and isolation

| Who | May | May not |
|---|---|---|
| Anonymous visitor | Get a CSRF token, start a demo session, log in with a password, call `/health` | Read any tenant data |
| Customer | Read their own orders | See another customer or tenant, or use admin routes |
| Upload admin (password login) | Pass the `can_upload` guard for Veloura | See another tenant |
| Demo admin | Hold an admin session for Veloura | Upload (403), or see another tenant |
| App database role | Read and write rows of the tenant set in the transaction; read `tenants` | Bypass RLS, own tables, or change `tenants` |
| Owner role | Run migrations and the seeder | Be used by the running API |

- **Layers:** the tenant comes from the signed JWT, then repository filters, then forced RLS with a non-owner role. AC4 and AC8 test the last two separately, so one can't hide a failure in the other.
- **What RLS doesn't cover:** RLS separates tenants, not customers. Separating two customers of one tenant, which includes two demo visitors, depends on the repository's customer filter. That's why AC7 and AC9 matter.
- **`tenants` is readable across tenants** by the app role. It holds only names, slugs and settings, and must never hold secrets.
- **Deleted or expired users:** a demo token expires no later than its user. Between expiry and cleanup the rows still exist but can't be reached.
- **Password login has no attempt limit** in this feature. The long random password (R23) is the mitigation until the general rate limits arrive.
- **Secrets:** the JWT secret, IP-hash secret, seeded admin password and both database URLs live only in `.env`, CI configuration and the host's settings. The deployed API isn't given the owner URL.
- **Personal data:** all seeded people are fictional. The only visitor data stored is the keyed IP hash.

## Out of scope

- `conversations` and `messages` (M3), and every later table, including `jobs` and `rate_counters`.
- The checkpoint ownership guard and graph-state isolation tests (M4).
- Upload routes (M2), and approvals or other admin features (M5, M7).
- Moving cleanup to the job worker (M2), and deleting checkpoints for expired users (M4).
- General per-user and per-tenant rate limits and LLM budgets (ADR-0018).
- Serving the SPA from FastAPI, the waking-up banner and the public launch (M9).
- Sign-up, password reset, email, refresh tokens, server-side session revocation and SSO.
- A login form in the SPA, and login attempt limits.
- The Oracle deploy, and creating the role, migrating and seeding on `prod` (R46).

## Constraints

- **Free:** Neon's free plan has 1 GB of storage and 100 CU-hours a month, and scales to zero after 5 minutes idle (ADR-0004). Each cleanup run wakes the database, so the interval must stay well above 5 minutes.
- **Render sleeps** after 15 minutes idle, so cleanup doesn't run then. That's why it also runs at startup.
- **Direct endpoint only** (ADR-0004, unchanged): both database URLs use Neon's direct endpoint. Transaction-local tenant context (R10, R12) would also work with the pooled one, so RLS doesn't block a later switch.
- **Render needs its secrets before the merge.** Merging to `main` deploys automatically, and the new version won't start without them (R40). The author sets `JWT_SECRET` and `IP_HASH_SECRET` in the Render dashboard first, checks that `APP_ENV` is `production`, and removes `DATABASE_URL`.
- **Existing M0b tests** expect `DATABASE_URL` in `render.yaml` (`test_render_yaml.py`, `test_m0b_repo_acceptance.py`). They must be updated with R46.
- **Dependencies:** `pwdlib` with argon2 and `PyJWT` are added with `uv add`, after checking cp313 wheels for `win_amd64`, `linux/amd64` and `linux/arm64` (`scripts/check_wheels.sh`).
- **Event loop:** argon2 is CPU-bound and memory-heavy, so it must run off the event loop. Async psycopg needs the Selector loop on Windows.
- **Test database:** integration tests migrate down and up, so they use only the `test` branch. They need an app-role URL for it as well as `TEST_DATABASE_URL`.
- **Existing behaviour:** `/health` always returns 200 within 5 seconds (ADR-0023), and the heavy AI libraries stay unloaded when the spike is off.
- **Style:** bash-compatible commands, and clear code the author can explain.

## Open questions

None open. Answers from the author, 2026-12-20:

- **Q1** Which Neon endpoint does app traffic use? Decided: the direct endpoint for everything. ADR-0004 is unchanged (see Constraints).
- **Q2** How does cleanup work across tenants under forced RLS? Decided: loop over the tenants, with one transaction each (R33).
- **Q3** Does M1 include password login? Decided: yes, API only with no form, plus a seeded upload admin (R23, R44, R45).
- **Q4** Where is the per-IP demo count stored? Decided: a keyed hash column on `users`, with a default cap of 5 an hour (R2, R30).
- **Q5** How does M1 reach `prod`? Decided: it doesn't yet. Render gets only `JWT_SECRET`, `IP_HASH_SECRET` and `APP_ENV`, and the README documents the production setup for the Oracle deploy feature (R46).
