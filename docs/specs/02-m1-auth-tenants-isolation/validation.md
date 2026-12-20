Result: PASS
Date: 2026-12-21

Validated at `1651869`. This replaces the FAIL report of 2026-12-20 on `ae6be13`; its flaky AC25 test is fixed.

- **Build tasks:** T1-T39 are all ticked (T39 is N/A, as recorded in `tasks.md`). T40-T43 are open, as expected: they are this stage and the ones after it.
- **"Local"** means this machine against the Neon `test` branch. **"CI"** means run [50664606250](https://github.com/faizparvez/supportops/actions/runs/50664606250) on `1651869`, the same commit.
- **"Live"** means `curl` through the Vite dev server (port 5173) to the API and the `dev` database.

## Checks

| Check | Command | Result |
|---|---|---|
| Everything | `bash scripts/check.sh` | Pass (exit 0) |
| Lint | `venv/Scripts/python -m ruff check .` | Pass |
| Format | `venv/Scripts/python -m ruff format --check .` | Pass |
| Types | `venv/Scripts/python -m mypy` | Pass |
| Backend tests | `venv/Scripts/python -m pytest` | Pass: 429 passed, 13 skipped in 13 min 28 s |
| AC25 test, repeated alone | same test, 5 runs | Pass: 5 of 5 |
| Wheels | `bash scripts/check_wheels.sh` | Pass (3 platforms) |
| Frontend lint | `npm run lint` | Pass |
| Frontend types | `npm run typecheck` | Pass |
| Frontend tests | `npm test` | Pass (32 tests) |
| Frontend build | `npm run build` | Pass |
| CI | run 50664606250 | Pass: backend (440 passed, 2 skipped), frontend and image; deploy skipped (not `main`) |

The rows from Lint to Frontend build, except the repeated test, are the steps of that one `check.sh` run.

## Acceptance criteria

Tests are in `backend/tests/` and passed locally unless stated.

| AC | Evidence | Result |
|---|---|---|
| AC1 | `test_migrations.py::test_upgrade_downgrade_upgrade` | Pass |
| AC2 | `test_rls_catalog.py` (3 tests; fails if it finds too few tables) | Pass |
| AC3 | `test_app_role.py`: attributes, membership and ownership locally; `test_migration_refuses_an_unsafe_app_role` (3 cases) in CI only | Pass |
| AC4 | `test_rls_raw_sql.py`: select, insert, update and delete on each RLS table | Pass |
| AC5 | `test_tenant_session.py` (2 tests, same backend PID checked) | Pass |
| AC6 | `test_foreign_keys.py` (order and item cases) | Pass |
| AC7 | `test_repository_isolation.py`: 7 probes with each tenant argument, and `test_every_repository_function_has_a_probe` | Pass |
| AC8 | `test_filters_alone_protect_tenant_b` (7 probes as superuser), CI only | Pass |
| AC9 | `test_customer_isolation.py` (repository and `GET /orders` with extra parameters) | Pass |
| AC10 | `test_app_role_can_read_tenants_without_context`, `test_app_role_cannot_write_tenants`, `test_health_with_only_the_owner_url_is_not_configured` | Pass |
| AC11 | `test_passwords.py::test_hash_is_argon2_and_verifies_only_the_right_password` | Pass |
| AC12 | `test_tokens.py::test_every_bad_token_gives_the_same_401` (the six cases and five more) | Pass |
| AC13 | `test_cookies.py`; token-not-in-body checks in `test_login.py` and `test_demo_login.py`. Live: `HttpOnly; Path=/; SameSite=lax`, no `Domain`, no `Secure` in development | Pass |
| AC14 | `test_guards.py` (5 tests) | Pass |
| AC15 | `test_csrf.py` (route walk with missing, wrong, earlier-session and right tokens), `test_login_issues_a_csrf_token_for_the_new_session`. Live: `POST /auth/logout` without the header gives 403 | Pass |
| AC16 | `test_auth_api.py::test_me_for_a_customer_and_an_admin`, `test_me_is_401_once_the_user_is_deleted` | Pass |
| AC17 | `test_orders_api.py::test_orders_need_a_customer_session`. Live: admin gets 403 | Pass |
| AC18 | `test_seeder.py::test_seeding_twice_refreshes_dates_without_duplicates`, `test_seed_data.py`. Live: 30 orders, all five statuses | Pass |
| AC19 | `test_demo_login.py::test_two_visitors_get_separate_copies`, `test_dates_are_relative_to_the_click` | Pass |
| AC20 | `test_the_session_ends_with_the_account`, `test_a_failure_while_copying_leaves_nothing` | Pass |
| AC21 | `test_demo_admin_signs_in_without_new_rows`, `test_without_seed_data_both_routes_give_503` | Pass |
| AC22 | `test_demo_cap.py::test_one_more_than_the_cap_is_refused`, `test_simultaneous_requests_cannot_pass_the_cap` | Pass |
| AC23 | `test_demo_cap.py` (0 and 1 proxies, raw IP never stored or logged), `test_client_ip.py` | Pass |
| AC24 | `test_cleanup.py::test_only_expired_demo_users_and_their_orders_go`; `test_no_orphans_are_left` in CI only | Pass |
| AC25 | `test_cleanup.py::test_a_failed_run_is_logged_and_retried`: passed in the full local run, in 5 of 5 repeats and in CI. Shutdown: `test_a_hanging_run_blocks_neither_startup_nor_shutdown` | Pass |
| AC26 | Vitest: `LoginPage`, `OrdersPage` and `AdminPage` tests cover both buttons, the order list, the admin page, 429 and the return to login on 401 | Pass |
| AC27 | Live: `curl -s http://localhost:5173/health` gave `{"status":"ok","db":"ok"}`. Search of `frontend/src` found no origin; `test_frontend_has_no_hardcoded_api_origin` | Pass |
| AC28 | `test_m1_repo_acceptance.py` (ADR-0024, index and roadmap M3 tests) | Pass |
| AC29 | Search of `backend/src` found no `os.environ` or `getenv`; `test_every_setting_is_named_in_env_example`, `test_two_apps_with_different_settings_report_different_health` | Pass |
| AC30 | `test_config.py::test_bad_secret_outside_development_is_refused_without_printing_it`, `test_development_replaces_missing_secrets_and_warns` | Pass |
| AC31 | CI log: `Cross-tenant leaks: 0 in 51 probes (PASS)`. `test_leak_counter.py::test_one_foreign_row_is_reported_as_one_leak`. Local: 0 in 44 | Pass |
| AC32 | Test tasks precede their code in `tasks.md` (T9-T10 before T11-T12, T13 before T14-T16, T19 before T20-T21, T22 before T23-T24, T31 before T32). `bash scripts/check.sh` exited 0 with "All checks passed." | Pass |
| AC33 | `test_login.py`: session, four identical failures with one verification each, logout | Pass |
| AC34 | `test_seeder.py::test_a_missing_or_short_password_writes_nothing` (missing and 19 characters) | Pass |
| AC35 | `test_no_database.py::test_the_app_runs_and_login_routes_are_unavailable` | Pass |
| AC36 | `test_render_yaml_declares_both_secrets_without_values`, `test_render_yaml_has_no_database_url`. README section read by hand: create role with SQL, migrate, seed (`README.md:175`) | Pass |

## Regressions and skips

- **No regression from `main` found.** The M0b tests that were removed or renamed relate to changes in the spec. This comes from the diff, reviewed in the 2026-12-20 validation; `main`'s suite wasn't rerun.
- **11 local skips need a superuser** (`test_app_role.py` 3, `test_cleanup.py` 1, `test_repository_isolation.py` 7). None is skipped in CI, where they pass.
- **2 skips are from M0b** (Render measurements, spec 01 T25). They also skip in CI and don't hide an M1 gap.

## Problems

None.

Notes that don't block:

1. The AC25 test allows up to five `/health` calls, because the first ping to remote Neon can exceed the 4-second limit (`backend/src/supportops/api/health.py:19`). The application is unchanged, so on a slow link the first `/health` after a start can still briefly report `db: error`, with status 200.
2. The CI deploy step that skips when no hook is configured (`.github/workflows/ci.yml`) runs only on `main`, so it hasn't run yet. Check it after the merge.
