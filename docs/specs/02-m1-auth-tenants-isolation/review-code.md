## Code review: 02-m1-auth-tenants-isolation
Verdict: APPROVED WITH SUGGESTIONS

Reviewed: `.claude/sdd/tmp/02-m1-auth-tenants-isolation.diff` (HEAD `911abb3`) against `spec.md`, `design.md`, `validation.md`, `test-report.md`, ADR-0012, 0013, 0018, 0023 and 0024. The code follows the design closely. Every acceptance criterion has code and a test that would fail if the behaviour broke. I found no critical or high findings. Line numbers are file lines.

### Acceptance criteria
| AC | Met? | Code | Test |
|---|---|---|---|
| AC1 | Yes | `migrations/versions/20261220_0002_tenants_users_orders.py:30-180` | `test_migrations.py::test_upgrade_downgrade_upgrade` |
| AC2 | Yes | migration `:164-172` (ENABLE, FORCE, policy) | `test_rls_catalog.py` (fails on an empty list) |
| AC3 | Yes | migration `:25-39` (`CHECK_APP_ROLE`, membership via `pg_has_role`), `:174-177` grants | `test_app_role.py` (role changes run in CI only) |
| AC4 | Yes | migration policy with `NULLIF(current_setting(..., true), '')` | `test_rls_raw_sql.py` |
| AC5 | Yes | `db/session.py:15-23` (`set_config(..., true)`) | `test_tenant_session.py` (same backend PID) |
| AC6 | Yes | composite FKs, migration `:124-129`, `:153-158` | `test_foreign_keys.py` |
| AC7 | Yes | `db/repositories/users.py`, `orders.py` (explicit filters) | `test_repository_isolation.py` (inspect-based coverage test, both tenant arguments) |
| AC8 | Yes (CI) | same | `test_filters_alone_protect_tenant_b`, `test_m1_acceptance.py:89` (CI only, see CR5) |
| AC9 | Yes | `repositories/orders.py:17-26`, `api/orders.py:47-54` (no ID parameters) | `test_customer_isolation.py` |
| AC10 | Yes | migration `:175` (`SELECT` only on `tenants`), `db/engine.py:47-60` (no fallback) | `test_app_role.py`, `test_health_with_only_the_owner_url_is_not_configured` |
| AC11 | Yes | `auth/passwords.py` | `test_passwords.py` |
| AC12 | Yes | `auth/tokens.py:61-74` (fixed alg, `require` list, `SessionClaims` parse) | `test_tokens.py`, `test_m1_acceptance.py:107` |
| AC13 | Yes | `auth/cookies.py:20-37` | `test_cookies.py`, token-not-in-body checks in `test_login.py`, `test_demo_login.py` |
| AC14 | Yes | `auth/dependencies.py:58-82` | `test_guards.py` |
| AC15 | Yes | `main.py:56` (app-wide `require_csrf`), `auth/dependencies.py:90-102` | `test_csrf.py` (route walk via `iter_route_contexts`, asserts it found routes) |
| AC16 | Yes | `api/auth.py:105-112` | `test_auth_api.py` |
| AC17 | Yes | `api/orders.py:47-50` (`require_role(CUSTOMER)`) | `test_orders_api.py` |
| AC18 | Yes | `seed/seeder.py`, `seed/data.py` (uuid5 IDs, upserts, deletes only seeded users' orders) | `test_seeder.py`, `test_seed_data.py` |
| AC19 | Yes | `demo/login.py:40-68`, `repositories/orders.py:28-68` | `test_demo_login.py` |
| AC20 | Yes | `auth/tokens.py:42-58` (`min(exp, expires_at)`), single transaction in `demo/login.py:47` | `test_the_session_ends_with_the_account`, `test_a_failure_while_copying_leaves_nothing` |
| AC21 | Yes | `demo/login.py:71-78`, `api/demo.py:28-30` | `test_demo_login.py` |
| AC22 | Yes | `demo/login.py:90-104` (advisory xact lock, then count) | `test_demo_cap.py` (N+1, N+5 concurrent, other IP, new app instance, sliding window) |
| AC23 | Yes | `demo/client_ip.py:26-45`, `--no-proxy-headers` in Dockerfile, README, CLAUDE.md | `test_client_ip.py`, `test_demo_cap.py` (table scan and caplog) |
| AC24 | Yes | `demo/cleanup.py:16-28`, `repositories/users.py:58-66`, `ON DELETE CASCADE` | `test_cleanup.py` (full snapshot both tenants; orphan check in CI) |
| AC25 | Yes | `main.py:36-46`, `demo/cleanup.py:31-39` | `test_a_failed_run_is_logged_and_retried`, `test_a_hanging_run_blocks_neither_startup_nor_shutdown` |
| AC26 | Yes | `frontend/src/pages/*`, `components/SignedInPage.tsx`, `lib/errors.ts` | `LoginPage.test.tsx`, `OrdersPage.test.tsx`, `AdminPage*.test.tsx`, `client.test.ts` |
| AC27 | Yes | `frontend/vite.config.ts` proxy, relative URLs in `api/client.ts` | `test_frontend_has_no_hardcoded_api_origin`; manual curl in `validation.md` |
| AC28 | Yes | `docs/adr/0024-...md`, index, roadmap M3 | `test_m1_repo_acceptance.py` |
| AC29 | Yes | `main.py:60` (`open_database(settings)`), no `os.environ` in `backend/src` | `test_m1_repo_acceptance.py`, `test_two_apps_with_different_settings_report_different_health` |
| AC30 | Yes | `config.py:106-124`, `hide_input_in_errors=True` | `test_config.py` |
| AC31 | Yes | `scripts/check_leaks.py`, `ci.yml` step with `!cancelled()` | `test_leak_counter.py`; CI log "0 in 51 probes" |
| AC32 | Yes | `tasks.md` order | Review (validation.md) |
| AC33 | Yes | `api/auth.py:80-102`, `verify_password` with `DUMMY_HASH` | `test_login.py` (spy confirms one verification for each failure) |
| AC34 | Yes | `seed/__main__.py:27-41` (checks before connecting) | `test_seeder.py::test_a_missing_or_short_password_writes_nothing` |
| AC35 | Yes | `db/engine.py:63-68` (`require_engine` gives 503) | `test_no_database.py` |
| AC36 | Yes | `render.yaml` | `test_render_yaml.py`; README section checked by hand |

No behaviour beyond the spec, apart from the small additions noted in "Done well" (an oversized-password 422 and the non-ASCII CSRF guard). Both support R44 and R20.

### Findings
| ID | Severity | File:line | Finding | Why it matters | Fix |
|---|---|---|---|---|---|
| CR1 | medium | `backend/src/supportops/demo/cleanup.py:25-27` | The per-tenant loop has no error handling of its own. If one tenant's transaction raises, the exception skips every tenant after it in slug order for that run. | R34 holds for one-off failures. But a failure that keeps happening in one tenant (bad data, a lock, a future table with a broken FK) would silently stop cleanup for every later tenant, and demo rows would pile up. The log would only say "cleanup failed". | Wrap each `tenant_session` block in `try/except Exception`, log the tenant ID with the traceback, and continue. Re-raise or return a failure count at the end so the loop still logs the run as failed. Add a test where tenant 1's purge raises and tenant 2's expired user is still deleted. |
| CR2 | low | `backend/src/supportops/auth/csrf.py:8`, `auth/dependencies.py:85-87` | Before login, every visitor's token is bound to the same fixed string `anon`, and that binding never expires. Anyone can get a valid signed `anon` token from `GET /auth/csrf`. | ADR-0024 chooses signing so that "an attacker who can set a cookie can't choose both halves". For the login routes the attacker doesn't need to choose them: they fetch a real token and plant it, which allows login CSRF (signing the victim into the attacker's session). The impact in this demo is small, but the ADR claims more than the code gives. security-reviewer should weigh it. | Either bind pre-login tokens to a random pre-session ID in its own cookie, or add a sentence to ADR-0024's tradeoffs saying the `anon` binding accepts login CSRF. |
| CR3 | low | `backend/src/supportops/auth/passwords.py:28-31` | `PasswordHash.verify` raises (pwdlib `UnknownHashError`) when a stored `password_hash` isn't a hash it recognises. Login then returns 500 instead of 401. | Only the seeder writes hashes today, so this can't happen yet. If a bad value is ever stored, though, one account would answer differently from the others, which breaks R44's "same 401 for every failure". | Catch pwdlib's hash errors in `verify_password` and return `False` after the same work, with a unit test that passes a malformed hash. |
| CR4 | low | `backend/src/supportops/main.py:64` | `allow_credentials=True` still has the comment "the auth cookie (ADR-0012) needs this from M1 on". ADR-0024, added in this change, says the cookie is first-party and needs no credentialed CORS. | This is the ADR drift seen before: the code comment points readers to the superseded decision. In development it also keeps a credentialed CORS allowance for `http://localhost:5173` that the proxy setup doesn't use. | Update the comment to cite ADR-0024 and say why the setting is kept, or remove the credentialed CORS allowance and the dev default origin. |
| CR5 | low | `backend/tests/integration/test_m1_acceptance.py:89` | Per `test-report.md`, the new AC8 customer-filter test has never run: it is CI-only. `validation.md` was run at `1651869`, before `a7ad9e9` (acceptance tests) and `911abb3` (database URLs changed to `SecretStr` in `config.py`, `migrations/env.py`, `spike/runner.py` and `conftest.py`). | A test that has never run can't support a "Met" verdict. `911abb3` also changes types on paths that only CI covers (the smoke container and the superuser fixtures). | Before `/ship-feature`, confirm a green CI run on HEAD that includes `test_customer_filter_works_without_rls` and the leak-count step. |
| CR6 | low | `frontend/src/pages/OrdersPage.tsx:57` | Order items use the React key `` `${item.sku}-${item.size}` ``. Nothing in the schema stops two lines of one order from having the same SKU and size. | Duplicate keys make React warn, and it can reuse the wrong element when the list changes. | Use the array index (the list is static), or add `id` to `OrderItemOut` and use it as the key. |

### Done well
- **Isolation tested layer by layer.** `run_probe` compares a full snapshot of tenant B before and after each probe, and runs every repository function three ways: the app role with tenant A's ID, the app role with tenant B's ID (RLS alone has to stop it), and the superuser (filters alone). An inspect-based coverage test fails when a new repository function has no probe. This is the pattern to copy for M2's `documents` and `chunks`.
- **Secure by default.** CSRF is an app-wide dependency (`main.py:56`), and the test walks routes with `iter_route_contexts` and asserts the walk found something. A new route is protected, and a broken walk can't pass by testing nothing.
- **The race closed in the database.** The per-IP cap takes `pg_advisory_xact_lock` before counting (`demo/login.py:93-95`). It is proven with N+5 concurrent requests, a new app instance, and a fixed-clock sliding-window test that checks `Retry-After` exactly.
- **Failure paths designed in.** Cookies are set only after the commit returns (`api/demo.py`), every login failure runs one argon2 verification (checked with a spy), `hide_parameters` and `hide_input_in_errors` keep data out of logs, and the review note about URLs in reprs was fixed together with a regression test (`test_database_urls_are_hidden_from_reprs`).

## Recheck 2026-12-21
Verdict: APPROVED WITH SUGGESTIONS

Scope: the uncommitted fixes on top of `911abb3` (cleanup.py, api/auth.py, Dockerfile, smoke_container.sh, README.md and three test files). Line numbers are file lines.

| ID | Status | Evidence |
|---|---|---|
| CR1 | Fixed | `demo/cleanup.py:26-36`: each tenant's `tenant_session` block has its own `try/except Exception`, which logs the tenant ID with the traceback and continues. After the loop it raises `RuntimeError` with the failure count, so `cleanup_loop` still logs the run as failed (AC25 behaviour unchanged). `CancelledError` is a `BaseException`, so shutdown still cancels the loop. Test: `test_cleanup.py:84-120` makes the first tenant raise, then asserts the second tenant was tried and cleaned, the first tenant's row survived (rollback), the run raised "1 tenant", and the log names the tenant ID. It would fail if the loop went back to one shared `try`. |
| SR1 | Fixed (author's variant) | `Dockerfile:60-63` sets `ENV APP_ENV=production`, so a host that forgets the variable gets Secure cookies, the 32-byte secret check and no localhost CORS. `smoke_container.sh:23-24, 90` passes `-e APP_ENV=development` explicitly, so the smoke run (no secrets) still starts. The other CI `docker run`s (`ci.yml:155, 163`) run `id` and `sh`, not the app, so they are unaffected. The `Settings` default stays `development` on purpose. This is acceptable because the image is the only production path, and local runs use `.env.example` (`APP_ENV=development`). README `:194` says the image defaults to production. Test: `test_m0b_repo_acceptance.py:372-375` checks both lines. |
| SR2 (length limits only) | Fixed | `api/auth.py:39-43`: `tenant` max 64, `email` max 254, `password` max 128, so Pydantic returns 422 before any database or argon2 work. Test: `test_login.py:91-102`, parametrized over all three fields, each one character over the limit (the email is exactly 255 characters). Attempt limiting is deferred to M3 (ADR-0018), as scoped. |

New findings (none critical or high):

| ID | Severity | File:line | Finding | Why it matters | Fix |
|---|---|---|---|---|---|
| CR7 | low | `backend/src/supportops/api/auth.py:43`, `backend/src/supportops/seed/__main__.py:32` | The seeder enforces a minimum of 20 characters for `SEED_ADMIN_PASSWORD` but no maximum, while login now refuses passwords over 128 characters with a 422. | If someone generates a long admin password (for example, 200 characters from a password manager), seeding succeeds, but that admin can never log in. The 422 doesn't say why. | Add the same 128 limit to the seeder's check, with one shared constant, and extend `test_a_missing_or_short_password_writes_nothing` with an over-long case. |
| CR8 | low | `backend/tests/integration/test_login.py:91-102` | The length test only covers values one character over each limit. Nothing shows that a value exactly at the limit is accepted. | If the limits were later tightened by mistake (for example, `email` to 64), every test would still pass while real addresses got a 422. | Add one case per field at the limit that expects 401 (accepted by validation, wrong credentials). |

CR2-CR6 remain as recorded above (low severity, out of scope for this round). Per the session notes, CR5 is closed by CI run 50675249700 on `911abb3`, which passed.
