---
name: project-m1-test-patterns
description: Spec 02 (M1 auth/tenants/RLS) test fixtures that matter, remote-Neon pitfalls, and which tests run only in CI
metadata:
  type: project
---

Acceptance gap tests for spec 02, written 2026-12-21 (not executed by this agent: no shell): `integration/test_m1_acceptance.py`, `unit/test_m1_app_acceptance.py`, `frontend/src/pages/AdminPage.acceptance.test.tsx`. Build-time tests are one file per component and already label ACs.

- `backend/tests/support/` is importable from any test (unlike fixtures in test modules): `api.py` (https client, sessions, CSRF), `tenants.py` (two tenants, snapshot, count_rows), `leaks.py`, `settings.py`.
- The `seed_database` fixture empties the database first. To test a reseed, call `seed()` directly. Its upload-admin password is `"x" * 20`.
- `superuser_engine` tests run in CI only; locally they skip.
- Use `leak_counter.record` for every isolation probe, so it counts in CI's leak report.

**Why:** tests use a remote Neon test branch, where the first connection can exceed the 4 s `/health` timeout.
**How to apply:** never assert `"db": "ok"` on one first ping; keep seeding per test low, since the full suite takes about 13 minutes locally. See [[project-test-patterns]].
