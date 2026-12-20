## Test report: 02-m1-auth-tenants-isolation

Commit under test: `1651869` plus the three new, uncommitted test files listed below.

| Run | Passed | Failed | Skipped |
|---|---|---|---|
| New backend integration tests (`backend/tests/integration/test_m1_acceptance.py`) | 15 | 0 | 1 |
| New backend unit tests (`backend/tests/unit/test_m1_app_acceptance.py`) | 9 | 0 | 0 |
| Full backend suite (`venv/Scripts/python -m pytest -v -rfEs`, 13m53s) | 451 | 2 | 14 |
| Rerun of `backend/tests/integration/test_cleanup.py` alone | 5 | 0 | 1 |
| Full frontend suite (`npm test`), including `AdminPage.acceptance.test.tsx` | 34 | 0 | 0 |

Ruff check, ruff format, mypy, and the frontend lint and typecheck are clean.

Status: no code bugs, test bugs, missing features or spec problems found. The full backend run was **not** green: two tests failed on dropped database connections and passed when their file was rerun. The full suite was not repeated.

### Failures (environment, 2)

Both raised `psycopg.OperationalError: server closed the connection unexpectedly` from the remote Neon test branch, during test setup and before any assertion ran. The reason the server closed the connections is not known. CI uses a local Postgres.

- `test_cleanup.py::test_only_expired_demo_users_and_their_orders_go` (AC24): dropped at line 73, while inserting order items for a demo customer.
- `test_cleanup.py::test_a_failed_run_is_logged_and_retried` (AC25): dropped at line 118, on the `TRUNCATE` that empties the database. This is not the `/health` latency problem fixed in `1651869`.

### Skips (14)

- 12 need `TEST_SUPERUSER_DATABASE_URL`, which only CI sets: 3 in `test_app_role.py`, 7 in `test_repository_isolation.py`, 1 in `test_cleanup.py`, and 1 in `test_m1_acceptance.py` (line 88, AC8). The last one is new and has never run anywhere until CI runs it.
- 2 in `test_m0b_repo_acceptance.py` wait for M0b's T25 measurements.

### Observation for code review

When a test fails, pytest prints its fixtures, and the `Settings` repr includes `database_url` with its password in clear text. Check whether the database URLs in `Settings` should be hidden from its repr.

### Not covered by automated tests

- AC32 (task order, passing `check.sh`) needs a review.
- AC27: only the proxy config is tested; the live request through both dev servers is manual.
- AC31: the job summary is visible only in a CI run.
- AC36: the README section is a manual check.

### Spec ambiguities left untested

- R29 doesn't say whether a visitor without a session gets 401 or 503 when no database is configured.
- R33 doesn't say what happens when `expires_at` equals the current time.
