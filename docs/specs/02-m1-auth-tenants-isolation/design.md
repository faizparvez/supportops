# Design 02: Auth, tenants and tenant isolation (M1 slim)

- **Spec:** [spec.md](spec.md)
- **Status:** Approved
- **Date:** 2026-12-20

## Summary

One Alembic migration creates four tables, forced row-level security (RLS) and the app role's grants. The API connects as `supportops_app` through a small `tenant_session()` helper that sets the tenant at the start of each transaction, and every query goes through repository functions that also filter by tenant and customer. Sessions are stateless JWT cookies, CSRF is one app-wide dependency, and cleanup is one asyncio task. This is the simplest design that meets the spec because it adds no service, no middleware and no session table, and each layer can be tested on its own.

## Components and files

Backend paths are relative to `backend/src/supportops/` unless they start with another folder.

| Component | Responsibility | Files (new or changed) | Requirements |
| --- | --- | --- | --- |
| Settings | New typed fields, secret validation, random development secrets | `config.py` (changed), `.env.example` (changed) | R15, R23, R30, R32, R33, R39, R40 |
| Database handle | Build the engine from the app's own `Settings`, using only `APP_DATABASE_URL`. Replaces the cached `get_engine()` (closes CR4) | `db/engine.py` (changed) | R9, R29, R39 |
| Tenant context | The only place that runs `set_config`, always transaction-local | `db/session.py` (new) | R10, R11, R12 |
| Models | SQLAlchemy models for the four tables | `db/models.py` (new), `backend/migrations/env.py` (changed: `target_metadata`) | R1, R2, R3 |
| Migration 0002 | Tables, constraints, indexes, RLS policies, role check, grants, downgrade | `backend/migrations/versions/20261220_0002_tenants_users_orders.py` (new) | R1-R8 |
| Repositories | All reads and writes of tenant data made by the API, with explicit filters | `db/repositories/__init__.py`, `tenants.py`, `users.py`, `orders.py` (new) | R7, R11, R13 |
| Passwords | argon2 hash and verify in a two-thread pool, plus a dummy hash | `auth/passwords.py` (new) | R14, R44 |
| Tokens | Create and decode the session JWT | `auth/tokens.py` (new) | R15, R17 |
| CSRF | Issue and check signed double-submit tokens | `auth/csrf.py` (new) | R20 |
| Cookies | Set and clear both cookies with the right attributes | `auth/cookies.py` (new) | R16, R45 |
| Auth dependencies | `Principal`, role guards, upload guard | `auth/dependencies.py` (new) | R10, R17, R18, R19 |
| Auth routes | CSRF, login, logout, me | `api/auth.py` (new) | R20, R21, R44, R45 |
| Orders route | The signed-in customer's orders | `api/orders.py` (new) | R22 |
| Demo routes and flow | One-click login, order copy, per-IP cap | `api/demo.py`, `demo/constants.py`, `demo/login.py`, `demo/client_ip.py` (new) | R26-R32 |
| TTL cleanup | Purge function and lifespan loop | `demo/cleanup.py` (new) | R33, R34 |
| App factory | Mount routers, add the app-wide CSRF dependency, start and stop cleanup, dispose the engine | `main.py` (changed) | R20, R34, R35 (API side), R39 |
| Health and spike | Use the app's database handle and `APP_DATABASE_URL` | `api/health.py`, `spike/runner.py` (changed) | R9, R39 |
| Seeder | Sample data and the idempotent seed command | `seed/__init__.py`, `seed/__main__.py`, `seed/data.py`, `seed/seeder.py` (new) | R11, R23, R24, R25 |
| SPA | Login, "My orders", admin page, error messages, API client | `frontend/src/App.tsx`, `App.test.tsx`, `main.tsx` (changed); `frontend/src/api/client.ts`, `api/auth.ts`, `api/orders.ts`, `pages/LoginPage.tsx`, `pages/OrdersPage.tsx`, `pages/AdminPage.tsx` and their tests (new); `frontend/src/api/health.ts` (deleted: unused once the M0a placeholder goes; M9 brings it back for the banner) | R35 |
| Dev proxy | Same-origin development | `frontend/vite.config.ts`, `frontend/package.json` and its lockfile (`react-router`) (changed) | R36 |
| Container | Stop uvicorn rewriting the client address | `Dockerfile` (changed: `--no-proxy-headers`) | R32 |
| CI | Create both roles, run tests as the right roles, report leaks | `.github/workflows/ci.yml`, `scripts/smoke_container.sh` (changed); `scripts/ci_create_roles.sql`, `scripts/check_leaks.py` (new) | R42, R43 |
| Dependencies | `pwdlib[argon2]`, `PyJWT`, added with `uv add` | `pyproject.toml`, `uv.lock` (changed) | R14, R15 |
| Render | Declare two secrets, drop `DATABASE_URL` | `render.yaml` (changed) | R46 |
| Docs | ADR-0024 and the doc updates | `docs/adr/0024-same-origin-spa-lax-cookie.md` (new); `docs/adr/README.md`, `docs/01-architecture.md`, `docs/02-roadmap.md`, `docs/04-resume-map.md`, `README.md`, `CLAUDE.md` (run command, current state) (changed); one-line `Revised` pointers in ADR-0003, 0012, 0013, 0018, 0023 | R37, R38, R46 |
| Test support | Settings helper, role URLs, two-tenant fixture, leak counter | `backend/tests/conftest.py` (changed), `backend/tests/support/` (new: `settings.py`, `leaks.py`, `tenants.py`) | R41, R42, R43 |

**Existing tests that must change**

| Test | Why |
|---|---|
| `test_health.py`, `test_m0b_health_acceptance.py`, `integration/test_db.py` | They patch or import `health.get_engine` / `get_engine`, which no longer exists |
| `test_spike.py`, `test_m0b_spike_acceptance.py` | They pass `database_url`; the spike now reads `app_database_url` |
| `test_config.py` | `Settings(app_env="production")` now needs both secrets |
| `test_render_yaml.py`, `test_m0b_repo_acceptance.py` | They expect `DATABASE_URL` in `render.yaml` |
| `test_m0b_scripts_acceptance.py` | `smoke_container.sh` now requires `APP_DATABASE_URL` |

## Interfaces

### Settings (`config.py`)

| Env name | Field and type | Default | Notes |
|---|---|---|---|
| `APP_DATABASE_URL` | `app_database_url: str \| None` | `None` | App role. The only URL the API uses |
| `TEST_APP_DATABASE_URL` | `test_app_database_url: str \| None` | `None` | App role on the test branch. Tests only |
| `TEST_SUPERUSER_DATABASE_URL` | `test_superuser_database_url: str \| None` | `None` | CI only. Blank locally, so AC8 and the role-change tests skip |
| `JWT_SECRET` | `jwt_secret: SecretStr \| None` | `None` | At least 32 bytes outside development |
| `IP_HASH_SECRET` | `ip_hash_secret: SecretStr \| None` | `None` | Same rule |
| `SESSION_TTL_HOURS` | `session_ttl_hours: int`, `ge=1` | 24 | |
| `DEMO_CUSTOMERS_PER_HOUR` | `demo_customers_per_hour: int`, `ge=1` | 5 | Per IP |
| `TRUSTED_PROXY_COUNT` | `trusted_proxy_count: int`, `ge=0` | 0 | |
| `CLEANUP_INTERVAL_MINUTES` | `cleanup_interval_minutes: int`, `ge=10` | 360 | Demo users live 24 hours, so 6-hourly is enough and saves Neon CU-hours on an always-on host. The minimum keeps it above Neon's 5-minute idle timeout |
| `SEED_ADMIN_PASSWORD` | `seed_admin_password: SecretStr \| None` | `None` | Checked by the seeder, not at API startup |

- Blank strings become `None` through the existing `empty_is_none` validator, extended to the new URL and secret fields.
- An `after` validator handles the secrets. Outside development, a missing or short secret raises `ValueError("JWT_SECRET must be at least 32 bytes when APP_ENV is not development")`. In development, a missing one becomes `secrets.token_urlsafe(32)` and logs a warning.
- `model_config` gains `hide_input_in_errors=True`. Without it, Pydantic's error text can include the raw input values, secrets included ([Pydantic config](https://pydantic.dev/docs/validation/latest/api/pydantic/config/)).
- This validation also applies to Alembic and the seeder, because they load the same `Settings`. The README's production section says so.

### Database (`db/engine.py`, `db/session.py`)

```python
@dataclass(frozen=True)
class Database:
    engine: AsyncEngine | None      # None: not configured, or the URL can't be parsed
    config_error: bool = False      # True: a URL is set but can't be parsed

def build_engine(url: str) -> AsyncEngine: ...          # today's pool options + hide_parameters=True
def open_database(settings: Settings) -> Database: ...  # never raises; reads app_database_url only

async def set_tenant(session: AsyncSession, tenant_id: UUID) -> None
    # SELECT set_config('app.tenant_id', :tenant_id, true)

@asynccontextmanager
async def transaction(engine: AsyncEngine) -> AsyncIterator[AsyncSession]
    # one session, one transaction, no tenant yet: for the R11 cases

@asynccontextmanager
async def tenant_session(engine: AsyncEngine, tenant_id: UUID) -> AsyncIterator[AsyncSession]
    # transaction() + set_tenant() before yielding
```

- `create_app()` stores `app.state.database = open_database(settings)`. Creating an engine opens no connection.
- `require_engine(request) -> AsyncEngine` is a dependency in `db/engine.py` that raises 503 when `engine` is `None`.
- `check_db(database: Database) -> DbStatus` replaces the argument-less version. `config_error` gives `"error"`, which keeps today's behaviour. The `get_db_check` override used by tests stays.
- Sessions use `expire_on_commit=False`, and routes use `async with tenant_session(...)` directly, not a `yield` dependency. By default a `yield` dependency's exit code runs **after** the response is sent ([FastAPI](https://fastapi.tiangolo.com/tutorial/dependencies/dependencies-with-yield/)), so a failed commit could follow a successful demo login.

### Repositories (`db/repositories/`)

```python
# tenants.py (no tenant filter: this is how a tenant is found)
async def get_tenant_by_slug(session, slug: str) -> Tenant | None
async def get_tenant(session, tenant_id: UUID) -> Tenant | None
async def list_tenant_ids(session) -> list[UUID]

# users.py
async def get_user(session, tenant_id: UUID, user_id: UUID) -> User | None
async def get_user_by_email(session, tenant_id: UUID, email: str) -> User | None
async def create_demo_customer(session, tenant_id: UUID, *, ip_hash: str, now: datetime, expires_at: datetime) -> User
async def recent_demo_signups(session, tenant_id: UUID, *, ip_hash: str, since: datetime, limit: int) -> list[datetime]  # newest first
async def delete_expired_demo_users(session, tenant_id: UUID, *, now: datetime) -> int

# orders.py
async def list_orders(session, tenant_id: UUID, customer_id: UUID) -> list[Order]   # items loaded, newest first
async def copy_orders(session, tenant_id: UUID, *, source_customer_id: UUID, customer_id: UUID, shift: timedelta) -> int
```

Time is always a `now` parameter, never read inside a repository or service, so tests pass a fixed clock. Routes pass `datetime.now(UTC)`.

### Auth (`auth/`)

```python
class Role(StrEnum): ADMIN = "admin"; CUSTOMER = "customer"

@dataclass(frozen=True)
class Principal: tenant_id: UUID; user_id: UUID; role: Role

class SessionClaims(BaseModel): sub: UUID; tenant_id: UUID; role: Role; jti: str; iat: int; exp: int

def create_session_token(user: User, settings: Settings, now: datetime) -> tuple[str, SessionClaims]
    # exp = now + SESSION_TTL_HOURS, or user.expires_at if that is earlier
def decode_session_token(token: str, settings: Settings) -> SessionClaims | None   # None for every failure

async def hash_password(password: str) -> str
async def verify_password(password: str, password_hash: str | None) -> bool
    # None: verifies against DUMMY_HASH and returns False

def issue_csrf_token(secret: str, binding: str) -> str            # "<random>.<hmac-sha256 hex>"
def csrf_token_is_valid(token: str, secret: str, binding: str) -> bool

# dependencies
def get_session_claims(request) -> SessionClaims | None
def get_principal(...) -> Principal                               # 401
def require_role(role: Role) -> Callable[..., Principal]          # 403
async def require_upload_admin(...) -> Principal                  # admin role, then reads users.can_upload
async def require_csrf(request: Request) -> None                  # 403; no-op for GET, HEAD, OPTIONS
```

- **Decoding** passes `algorithms=["HS256"]` and `options={"require": ["exp", "iat", "sub", "tenant_id", "role", "jti"]}`. PyJWT checks `exp` only if it is present, so `require` is needed ([PyJWT API](https://pyjwt.readthedocs.io/en/stable/api.html)). The payload is then parsed by `SessionClaims`, so a bad UUID or role is also `None`.
- **CSRF binding** is the session's `jti`, or the fixed string `anon` when there is no valid session. The HMAC key is `JWT_SECRET`, and the message is `csrf:<binding>:<random>`. The `csrf:` prefix keeps the two uses apart: a JWT's signed text never contains a colon.
- **Cookies:** `session` (`HttpOnly`) and `csrf_token` (readable). Both use `SameSite=Lax`, `Path=/`, no `Domain`, and `Secure` unless `APP_ENV=development`. `session` has a `Max-Age` that matches `exp`.

### HTTP routes

All `POST` routes also return 403 `{"detail": "CSRF check failed"}`. Every route marked DB returns 503 `{"detail": "Service unavailable"}` if no database is configured.

| Method and path | Request | Success | Errors |
|---|---|---|---|
| `GET /auth/csrf` | None | 200 `{"csrf_token": "..."}` and sets `csrf_token` | None |
| `POST /auth/login` (DB) | `{"tenant": str, "email": str, "password": str}`, password at most 128 characters | 200 `UserInfo`, sets both cookies | 401 `{"detail": "Invalid credentials"}`, 422 |
| `POST /auth/logout` | None | 204, clears both cookies, with or without a session | None |
| `GET /auth/me` (DB) | Session cookie | 200 `UserInfo` | 401 `{"detail": "Not authenticated"}` |
| `GET /orders` (DB) | Session cookie | 200 `[OrderOut]` | 401, 403 for an admin |
| `POST /demo/customer` (DB) | None | 201 `UserInfo`, sets both cookies | 429 with `Retry-After`, 503 if seed data is missing |
| `POST /demo/admin` (DB) | None | 200 `UserInfo`, sets both cookies | 503 if seed data is missing |

```python
class UserInfo(BaseModel): role: Role; tenant_name: str; is_demo: bool; expires_at: datetime | None
class OrderItemOut(BaseModel): sku: str; name: str; size: str | None; qty: int; price_cents: int; final_sale: bool
class OrderOut(BaseModel):
    id: UUID; order_number: str; status: str; placed_at: datetime; delivered_at: datetime | None
    total_cents: int; currency: str; items: list[OrderItemOut]
```

### Demo, cleanup and seeder

```python
# demo/client_ip.py
def client_ip(request: Request, trusted_proxy_count: int) -> str   # normalised; "unknown" if there's none
def hash_ip(ip: str, secret: str) -> str                           # HMAC-SHA256 hex

# demo/login.py
class SeedDataMissing(Exception): ...
class DemoCapReached(Exception): retry_after: int
async def create_demo_session_user(engine, *, ip_hash: str, cap: int, now: datetime) -> tuple[Tenant, User]
async def get_demo_admin(engine) -> tuple[Tenant, User]

# demo/cleanup.py
async def purge_expired_demo_users(engine: AsyncEngine, now: datetime) -> int
async def cleanup_loop(engine: AsyncEngine, interval: timedelta) -> None

# seed/seeder.py
async def seed(engine: AsyncEngine, *, admin_password: str, now: datetime) -> None
```

- **Seed command:** `venv/Scripts/python -m supportops.seed`. It exits with 1 and a message if `DATABASE_URL` or a valid `SEED_ADMIN_PASSWORD` is missing. It runs on `selector_loop`, because async psycopg needs it on Windows.
- **API run command** gains `--no-proxy-headers` in the README, `CLAUDE.md` and the Dockerfile.

### SPA routes

Pages live under `/app`: `/app/login`, `/app/orders` and `/app/admin`. `/` redirects to `/app/login`. The prefix avoids collisions with `/orders` now and the planned `/admin/...` API routes in M5.

## Data changes

Migration `0002`, after the empty baseline. All IDs are `uuid`, all times `timestamptz`.

| Table | Columns | Constraints and indexes |
|---|---|---|
| `tenants` | `id`, `name`, `slug`, `settings jsonb NOT NULL DEFAULT '{}'` | PK `id`; unique `slug` |
| `users` | `id`, `tenant_id`, `email`, `password_hash` null, `role`, `is_demo` default false, `can_upload` default false, `expires_at` null, `ip_hash` null, `created_at` default `now()` | PK `id`; FK `tenant_id -> tenants(id)`; unique `(tenant_id, id)`; unique `(tenant_id, email)`; check on `role`; check `email = lower(email)`; partial index `(tenant_id, ip_hash, created_at) WHERE ip_hash IS NOT NULL`; partial index `(tenant_id, expires_at) WHERE is_demo` |
| `orders` | `id`, `tenant_id`, `customer_id`, `order_number`, `status`, `placed_at`, `delivered_at` null, `total_cents`, `currency` | PK `id`; FK `(tenant_id, customer_id) -> users(tenant_id, id) ON DELETE CASCADE`; unique `(tenant_id, id)`; unique `(tenant_id, customer_id, order_number)` (also the lookup index); checks on `status` and `total_cents >= 0` |
| `order_items` | `id`, `tenant_id`, `order_id`, `sku`, `name`, `size` null, `qty`, `price_cents`, `final_sale` default false | PK `id`; FK `(tenant_id, order_id) -> orders(tenant_id, id) ON DELETE CASCADE`; index `(tenant_id, order_id)`; checks `qty > 0`, `price_cents >= 0` |

`tenants.settings` holds `{"seeded_at": "<ISO time>"}`, written by the seeder. Demo login uses it to shift dates.

**Policy** on `users`, `orders` and `order_items`:

```sql
ALTER TABLE orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE orders FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON orders
  USING      (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);
```

The `true` argument returns `NULL` instead of an error when the setting doesn't exist ([PostgreSQL 17](https://www.postgresql.org/docs/17/functions-admin.html)), and `NULLIF` turns an empty string into `NULL`. Comparing with `NULL` matches no row, so reads return nothing and inserts are refused.

**Role check,** the first statement of `upgrade()`. It is a PL/pgSQL `DO` block, so it also works with `alembic upgrade --sql`. It raises an exception if:

1. `supportops_app` isn't in `pg_roles`. The message says to create it **with SQL**, and names the README section.
2. The role, or any role it is a member of (`pg_has_role(..., 'MEMBER')`), has `rolsuper` or `rolbypassrls`. The message gives `ALTER ROLE supportops_app NOSUPERUSER NOBYPASSRLS` and says to recreate a role made in the Neon Console. Membership matters because Neon Console roles join `neon_superuser` ([Neon: roles](https://neon.com/docs/manage/roles)).

**Grants** to `supportops_app`: `USAGE` on schema `public`; `SELECT` on `tenants`; `SELECT, INSERT, UPDATE, DELETE` on the other three. M1's code doesn't run every one of those statements, but AC4 requires a cross-tenant update or delete to affect **0 rows**. Without the privilege it would fail with "permission denied" and never test the policy. `TRUNCATE` isn't granted, because it ignores RLS ([PostgreSQL 17: row security](https://www.postgresql.org/docs/17/ddl-rowsecurity.html)).

**Rollback:** `downgrade()` drops `order_items`, `orders`, `users` and `tenants` in that order, then revokes the schema grant. Policies, indexes and table grants go with the tables. All data in them is lost, which is acceptable because it is all seed or demo data. The migration runs in one transaction, so a failed upgrade leaves nothing behind.

## Flow

```mermaid
sequenceDiagram
    participant B as Browser (SPA)
    participant A as FastAPI
    participant P as Postgres (supportops_app)
    B->>A: GET /auth/csrf
    A-->>B: csrf_token cookie + body
    B->>A: POST /demo/customer + X-CSRF-Token
    A->>A: check CSRF, get client IP, HMAC it
    A->>P: BEGIN
    A->>P: SELECT tenant by slug
    A->>P: set_config('app.tenant_id', id, true)
    A->>P: pg_advisory_xact_lock(hash of ip_hash)
    A->>P: SELECT recent sign-ups for ip_hash
    alt cap reached
        A->>P: ROLLBACK
        A-->>B: 429 + Retry-After
    else allowed
        A->>P: INSERT user, copy orders and items with shifted dates
        A->>P: COMMIT
        A-->>B: 201 + session cookie + new csrf_token
    end
    B->>A: GET /orders
    A->>A: cookie to Principal, customer role
    A->>P: BEGIN, set_config, SELECT with tenant and customer filters, COMMIT
    A-->>B: orders with items
```

**Demo customer login**

1. The SPA calls `GET /auth/csrf` before each `POST`, so its token always matches the current session, even if an old one has expired.
2. `require_csrf` compares the header with the cookie in constant time, then checks the HMAC for the current binding. Failure: 403.
3. `require_engine` gives 503 if no database is configured.
4. `client_ip` picks the address (see Security), and `hash_ip` hashes it.
5. One transaction finds the tenant by slug and sets it. A missing tenant, `seeded_at`, sample customer or sample order raises `SeedDataMissing`: rollback and 503.
6. `pg_advisory_xact_lock(hashtextextended(ip_hash, 0))` makes requests from the same IP wait for each other until commit. The next request then counts the row this one added.
7. `recent_demo_signups` returns at most `cap` creation times from the last hour. If there are `cap` of them, `Retry-After` is the number of seconds until the oldest is an hour old, rounded up, at least 1.
8. Insert the user, with email `demo-<id>@veloura.example`. Load the sample orders with items and insert copies with new IDs and the same order numbers. Each date moves by `now - seeded_at`, so "delivered 5 days ago" stays true at the moment of the click.
9. After the commit, create the JWT and set both cookies. Any error before the commit rolls everything back and sets no cookie.

**Demo admin login** runs steps 1-3, then reads the seeded admin by email and sets the cookies.

**Password login**

1. In one transaction, find the tenant by slug. If it exists, set it and read the user by email (lowercased). End the transaction, so no connection is held during hashing.
2. Call `verify_password` once, with the user's hash or `None`. An unknown slug, an unknown email and a user without a password all reach the dummy hash.
3. Failure: 401. Success: the same cookies as demo login.

**Cleanup**

1. The lifespan starts `cleanup_loop` with `asyncio.create_task` if there is an engine. It doesn't wait for it.
2. Each run reads the tenant IDs in one transaction, then opens one `tenant_session` per tenant and calls `delete_expired_demo_users`. The cascade removes orders and items.
3. The loop catches `Exception`, logs it, and sleeps until the next interval.
4. On shutdown the task is cancelled and awaited, then the engine is disposed.

**Seeder**

1. Validate the settings before opening a connection.
2. Per tenant, one transaction: upsert the tenant with a new `seeded_at`, set the tenant context, and upsert its seeded users by fixed ID (`uuid5`).
3. Delete the orders of those seeded users only, then insert them again with dates relative to `now`. A second run therefore refreshes the dates, creates no duplicates and never touches demo customers.

Veloura gets a sample customer, a demo admin (`is_demo = true`, no `expires_at`, no password) and an upload admin. The PM-app tenant's users have no password and `can_upload = false`.

## Error handling

| Failure | User sees | Logged |
|---|---|---|
| No database configured | 503 generic. `/health`: 200, `not_configured` | Nothing per request |
| `APP_DATABASE_URL` can't be parsed | 503 generic. `/health`: 200, `error` | Error at startup with the exception class only, never the URL |
| Database unreachable or not migrated | 500 generic. `/health` reports connection errors as `error` | Full traceback, without SQL parameters (`hide_parameters`) |
| Seed data missing | 503 generic | Warning naming the seed command |
| Demo cap reached | 429 with `Retry-After`. SPA: "Too many demo sessions from your network. Try again in N minutes." | Info, without the IP or its hash |
| Order copy fails | 500 generic, no rows left, no cookie | Traceback |
| Missing, expired, tampered or malformed JWT | 401, same body. SPA returns to login with "Your session has expired" | Nothing, to avoid logging tokens |
| Valid JWT, user row gone (`/auth/me`, upload guard) | 401 | Nothing |
| Wrong role or no upload right | 403 | Nothing |
| CSRF failure | 403. SPA: generic error | Nothing |
| Login failure | 401, same body for all four cases | Nothing: a log line could reveal which accounts exist |
| Cleanup run fails | Nothing | Traceback; retried at the next interval |
| Secret missing or short outside development | The process exits at startup | Variable name and rule, never the value |
| Role missing or able to bypass RLS | `alembic upgrade` fails and rolls back | The message from "Data changes" |
| Seeder setting missing or short | Exit 1, no rows written | Which setting and the 20-character minimum |

## Security, privacy and isolation

| Rule | Enforced by |
|---|---|
| Tenant comes from the verified session | `get_principal` is the only source. No route has a tenant or customer parameter (R10, R22) |
| Every transaction sets its tenant | `tenant_session` is the normal way to open a session. `transaction()` is used only for the R11 cases |
| Tenant context never leaks to another request | `set_config(..., true)` ends with the transaction. A source test allows `set_config` only in `db/session.py` and no session-level `SET` (R12) |
| Explicit filters | Every `users.py` and `orders.py` function takes `tenant_id`, and order functions also take the customer ID. A test checks the signatures (R13) |
| Database refuses other tenants | Forced RLS, and a non-owner role without `BYPASSRLS` (R6, R8) |
| No cross-tenant links | Composite foreign keys (R4). The cascade works under forced RLS because foreign-key actions bypass row security |
| Owner URL not used by the API | `open_database` and the spike read only `app_database_url`. There is no fallback (R9) |
| Passwords | argon2 in a two-thread pool. This keeps the event loop free and limits how much memory parallel logins can use. `DUMMY_HASH` is a constant, and a unit test checks that its parameters match the current hasher (R14, R44) |
| CSRF on every state change | `FastAPI(dependencies=[Depends(require_csrf)])`, so a new route is protected by default (R20) |
| Upload right is current | `require_upload_admin` reads `users.can_upload` on each call (R19) |
| Demo token doesn't outlive its user | `exp` is the earlier of the session lifetime and `expires_at` (R15) |
| Raw IP never stored or logged | Only the HMAC goes to the database. IPv6 is cut to its /64 first, and an IPv4-mapped IPv6 address is treated as IPv4 (R31) |
| Forged `X-Forwarded-For` | With 0 proxies the header is never read. With N, the Nth entry from the right is used. If there are fewer entries, or it isn't an IP, the socket address is used, so a bad header can't create a new bucket (R32) |
| uvicorn's own header handling | By default uvicorn trusts forwarded headers from localhost and replaces the client address ([uvicorn settings](https://uvicorn.dev/settings/)). `--no-proxy-headers` turns that off, and a test checks the Dockerfile and documented commands |
| Secrets | `SecretStr` fields, `hide_input_in_errors`, and `sync: false` entries without values in `render.yaml` (R40, R46) |

**Limits to know about**

- RLS doesn't separate two customers of one tenant. The customer filter does, so AC7 and AC9 cover it.
- A logged-out JWT stays valid until `exp` if someone copied it (R45).
- uvicorn's access log prints the socket address. Behind a proxy that is the proxy's address, and it isn't application code (R31).
- An unknown tenant slug skips one query, so timing may show whether a slug exists. Slugs aren't secret, and whether an account exists stays hidden.

## Test strategy

Isolation, authorisation and cleanup tests are written first and seen to fail (R41).

**Database roles.** `conftest.py` copies `TEST_DATABASE_URL` into `DATABASE_URL` and `TEST_APP_DATABASE_URL` into `APP_DATABASE_URL` before settings load, and sets fixed test secrets. In CI, `scripts/ci_create_roles.sql` runs as `postgres` and creates `supportops_owner` (neither superuser nor `BYPASSRLS`, owner of the test database) and `supportops_app`. Migrations and fixtures use the owner, the API and isolation tests use the app role, and tests marked "CI" below need the superuser URL. All integration tests that call the API use httpx `AsyncClient` with `base_url="https://test"`, so `Secure` cookies round-trip under `APP_ENV=test`.

**Leak count.** `LeakCounter.record(probe, returned_ids, foreign_ids)` counts probes and foreign IDs. Repository, endpoint and raw SQL tests all use it. When `LEAK_REPORT` is set, pytest writes the totals to that JSON file at the end. CI then runs `scripts/check_leaks.py`, even if tests failed. It prints the totals, adds them to the job summary, and exits 1 if leaks aren't 0, probes are 0 or the file is missing.

| Acceptance criterion | Test type (unit, integration, e2e) | What it checks |
| --- | --- | --- |
| AC1 | Integration | `test_migrations.py`: up, down, up as owner; table list is the four plus `alembic_version` |
| AC2 | Integration | `test_rls_catalog.py`: each table with `tenant_id` has `relrowsecurity` and `relforcerowsecurity`; fails on an empty list |
| AC3 | Integration; role changes CI | `test_app_role.py`: no owned tables, four attributes false. CI renames the role, then gives it `BYPASSRLS`, runs the migration each time, checks the message, and restores the role in `finally` |
| AC4 | Integration | `test_rls_raw_sql.py`: unfiltered select, insert, update and delete as the app role |
| AC5 | Integration | `test_tenant_session.py`: `pool_size=1, max_overflow=0`; same backend PID, then zero rows and no error |
| AC6 | Integration | `test_foreign_keys.py`: cross-tenant order and item inserts as owner fail |
| AC7 | Integration | `test_repository_isolation.py`: one probe per function. Functions found with `inspect` must equal the probe list |
| AC8 | Integration, CI | The same probes on a superuser connection |
| AC9 | Integration | `test_customer_isolation.py`: A2 against A1, by repository and by `GET /orders` with extra parameters |
| AC10 | Integration and unit | App role reads `tenants` but can't write; health with only `DATABASE_URL` set |
| AC11 | Unit | `test_passwords.py`: prefix, right and wrong password, dummy hash parameters |
| AC12 | Unit | `test_tokens.py`: the six bad tokens through the real dependency, same 401 body |
| AC13 | Integration and unit | `test_cookies.py`: attributes for `production`, `test` and `development`; JWT absent from bodies |
| AC14 | Integration | `test_guards.py`: a test-only router added to the app; the owner changes the flag; 404 on a normal app |
| AC15 | Integration and unit | `test_csrf.py`: missing, wrong, earlier-session and right tokens. The route walk uses `fastapi.routing.iter_route_contexts(app.routes)`, because the installed FastAPI keeps included routers nested, so a plain loop over `app.routes` would miss their routes. It fails if it finds no unsafe route |
| AC16, AC17 | Integration | `test_auth_api.py`, `test_orders_api.py` |
| AC18 | Unit and integration | `test_seed_data.py` (order mix, fixed clock), `test_seeder.py` (run twice, demo customer untouched) |
| AC19 | Integration | `test_demo_login.py`: seeds with a clock 40 days ago and clicks now. Moving the click into the future would make PyJWT reject the token's `iat` |
| AC20 | Integration | Expiry and `exp`; a SQLAlchemy event raises on the `order_items` insert, then row counts are unchanged |
| AC21 | Integration | Admin session, unchanged count, 503 with empty tables |
| AC22 | Integration | `test_demo_cap.py`: N+1, N+5 at once with `asyncio.gather`, another IP, a new app instance with the same secret |
| AC23 | Unit and integration | `test_client_ip.py` (proxy counts, forged entries, /64, mapped IPv4, bad values); a scan of the tables and `caplog` for the raw IP; `--no-proxy-headers` in the Dockerfile, README and `CLAUDE.md` |
| AC24 | Integration; orphan check CI | `test_cleanup.py`: expired users in both tenants, everything else unchanged |
| AC25 | Integration and unit | First run raises, `/health` still answers, second run succeeds; clean shutdown |
| AC26 | Unit (Vitest) | Page tests with a stubbed `fetch`; the query cache is cleared on login, logout and 401 |
| AC27 | Manual e2e and unit | `/validate` runs the `curl`; a test searches `frontend/src` for `http://` and `https://` API origins |
| AC28, AC36 | Unit | `test_m1_repo_acceptance.py`: ADR, index, roadmap and `render.yaml`. README section is a manual check |
| AC29 | Unit and integration | Source search; every `Settings` field is named in `.env.example`; two apps with different settings report different health |
| AC30 | Unit | `test_config.py`: missing and short secrets, secret absent from the error, development warning |
| AC31 | Unit and CI | `test_leak_counter.py`: self-test reports 1; `check_leaks.py` exit codes. CI shows the summary |
| AC32 | Review | Task order in `tasks.md`; `bash scripts/check.sh` |
| AC33 | Integration | `test_login.py`: success, four identical failures, one verification each (spy), logout |
| AC34 | Integration | Seeder with a missing and a short password writes no rows |
| AC35 | Unit | Production settings without a database: app starts, health, 503 on the three login routes |

The container smoke test passes only `APP_DATABASE_URL`, and its existing `"db":"ok"` check proves the app role can connect (R42). That job doesn't run migrations, so one logged cleanup error is expected there and also shows that it doesn't affect `/health` (R34).

## Alternatives considered

1. **A server-side session table instead of a JWT.** It would allow real logout, but it adds a table, a query per request and a tenant lookup before RLS applies. ADR-0012 already chose JWTs, and revocation is out of scope.
2. **CSRF as ASGI middleware.** It would cover non-FastAPI routes too, but there are none. An app-wide dependency covers every route, uses the same injection as the other guards and is easier to explain.

## Risks and constraints

| Risk | Mitigation |
|---|---|
| **The merge breaks Render.** The app won't start there without the secrets | The author sets `JWT_SECRET` and `IP_HASH_SECRET`, checks `APP_ENV=production` and removes `DATABASE_URL` in the dashboard **before** merging |
| Isolation tests pass for the wrong reason, because the role bypasses RLS | AC3 checks the role itself, and AC4 and AC8 test each layer alone |
| Isolation tests are skipped locally without `TEST_APP_DATABASE_URL` | The skip message names the variable. In CI, zero probes fails the job |
| Neon compute: 100 CU-hours a month | Cleanup every 6 hours wakes the database 4 times a day. At about 5 minutes each and 0.25 CU, that is roughly 2.5 CU-hours a month if the API never sleeps (hourly would be about 15). An expired demo user's rows can remain for up to 6 hours |
| Many requests from one IP wait on the lock and hold pool connections (maximum 10) | The transaction is short, and requests over the cap end right after the count. General rate limits come later (ADR-0018) |
| argon2 uses a lot of memory per hash, and login has no attempt limit | The two-thread pool limits parallel hashes. Render has no database, so login returns 503 before hashing |
| In development, a random secret ends sessions on each reload | The warning says so. Setting the two secrets in `.env` fixes it |
| Wheels for cp313 on three platforms | `pwdlib` is pure Python ([PyPI](https://pypi.org/project/pwdlib/)), and `argon2-cffi-bindings` has `abi3` wheels for all three ([PyPI](https://pypi.org/project/argon2-cffi-bindings/#files)). `scripts/check_wheels.sh` confirms the full set, PyJWT included |
| The Vite proxy can't reach `localhost` on Windows if it resolves to IPv6 | The proxy target is `http://127.0.0.1:8000`, for `/auth`, `/demo`, `/orders` and `/health`. Vite matches by path prefix ([Vite](https://vite.dev/config/server-options)) |

## ADRs needed

Decided: writing ADR-0024 and the `Revised` notes is the first task in `tasks.md`.

- **ADR-0024: Same-origin SPA with a `SameSite=Lax` session cookie** (R37). It supersedes ADR-0012's cookie section and names the cross-origin and Cloudflare Pages lines it changes in ADR-0003 and ADR-0023. It also records the CSRF choice: a signed double-submit token bound to the session.

No other new ADR is needed. The policy's missing-or-empty handling and the demo cap on `users` refine ADR-0013 and ADR-0018, so each gets a one-line `Revised` note.

## Open questions

None.
