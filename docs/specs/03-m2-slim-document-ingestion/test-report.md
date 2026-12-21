## Test report: 03-m2-slim-document-ingestion
Commands:
- `venv/Scripts/python -m pytest backend/tests/integration/test_m2_acceptance.py -q`
- `venv/Scripts/python -m pytest -q` (full backend suite, 706 collected)
- `venv/Scripts/python -m pytest backend/tests/integration/test_worker_{leases,lifespan,pipeline,tenants}.py -q` (rerun of flaky failures)
- `npm test` in frontend/

| Suite | Total | Passed | Failed | Errors | Skipped |
|---|---|---|---|---|---|
| test_m2_acceptance.py | 6 | 3 | 3 | 0 | 0 |
| Backend full (first run) | 706 | 658 | 5 | 16 | 27 |
| Rerun of the 21 flaky failures/errors | 20 | 20 | 0 | 0 | 0 |
| Frontend (vitest) | 54 | 54 | 0 | 0 | 0 |

Status (first run): FAILURES (3 genuine, all in the new acceptance test). Fixed: see "After the fix" below.

### Failures

**1. test_m2_acceptance.py::test_unreadable_pdf_upload_lists_its_fixed_message_only[broken | encrypted | no-text]** (3 failures)
- Type: assertion. Key line: `AssertionError: jobs.last_error is never returned`. The listing correctly shows the fixed message, status failed, and chunk_count 0.
- Classification: **test bug**.
- Root cause: backend/tests/integration/test_m2_acceptance.py:182-183 asserts that no `jobs.last_error` text appears in the response body. For document errors the worker deliberately stores the same fixed message in both columns (backend/src/supportops/jobs/worker.py:297, `last_error=error.message`). That is allowed by spec R22, which only requires `last_error` to hold the exception type and message, and R11, which forbids returning `last_error` as a field. The substring check therefore matches the legitimate `documents.error` value. The API behaviour is correct: the listing has no `last_error` field.
- Fix (test-writer): for document-error cases, assert that the response items have no `last_error` key. Keep the substring check only for the unexpected-exception path, where `last_error` is `Type: message` and differs from the fixed text. Alternatively skip texts equal to `item["error"]`.

**2. Flaky (not code or test defects): 5 failed and 16 errors in the first full run, all in test_worker_leases, test_worker_lifespan, test_worker_pipeline and test_worker_tenants** (test_retries_until_max_then_fails and test_markdown_reaches_indexed failed; the other 16 errored in fixtures)
- Type: environment. Errors were `failed to resolve host 'ep-...neon.tech' getaddrinfo failed`, `server closed the connection unexpectedly` and `the connection is closed`, all against Neon. They did not appear in the targeted run, which used the same Neon database.
- Rerun once, as instructed: all 20 tests in those four files passed (5m33s). The failures were network flakiness against Neon.

### Warnings
- Neon latency makes the full backend suite slow: the first run took 48m39s, so the 706-test full suite is slow to run.
- The `ConnectionTimeout` failures mentioned in the task did not appear. The flakiness showed up as DNS failures and dropped connections instead. The tests have no retry or tolerance for connection drops.
- 27 skips: most are "CI only: TEST_SUPERUSER_DATABASE_URL not set" (RLS and isolation checks in test_repository_isolation, test_cleanup and test_m1_acceptance, which need a superuser URL). They run only in CI, so those isolation checks were not exercised locally. Two are M0b T25 pending.
- Only 6 acceptance tests were written for M2. The spec's ACs (e.g. AC11 chunk cap and NUL handling) are covered by the test_worker_pipeline tests, which passed on rerun.

### After the fix

- Fix: the three bad-PDF cases now assert that `item["error"]` equals the fixed message for that case and that the item has no `last_error` key. The substring check against `jobs.last_error` stays only in the AC13 retry test, where `last_error` is `Type: message` and differs from the fixed text. The constant `SECRET_DETAIL` was renamed to `INTERNAL_DETAIL` because ruff's S105 flags any name containing "secret".
- Local: `timeout 600 venv/Scripts/python -m pytest backend/tests/integration/test_m2_acceptance.py -q` → `6 passed in 108.29s`.
- CI: run [50801560406](https://github.com/faizparvez/supportops/actions/runs/50801560406) on `502326b`. Backend, Frontend and Image passed. Deploy was skipped, by design (it runs only on `main`). Backend: `704 passed, 2 skipped in 43.18s` (698 from run 50763166457 plus the 6 new tests), `test_m2_acceptance.py ......`, `test_real_model.py .`, `Cross-tenant leaks: 0 in 112 probes (PASS)`. The 2 skips are M0b's T25 rows.

Verdict: PASS. All tests pass in CI, with no code bugs, no missing features and no open test bugs. The local suite still sees network failures against Neon (see Warnings).
