Verdict: APPROVED WITH SUGGESTIONS
Reviewed-hash: 31ec3a1c0beffa0f166cb0c41d8df1b9aa693bb4
Date: 2026-12-21

## Must fix (critical and high)
None.

## Fixed after review (recheck 2026-12-21, see review-code.md)
- [x] CR1 medium: demo cleanup catches errors per tenant, logs them and moves on to the next tenant, then raises a summary error. A test checks that tenant 2 is cleaned when tenant 1 fails.
- [x] SR1 medium: the Dockerfile sets `APP_ENV=production`, `scripts/smoke_container.sh` passes `APP_ENV=development` explicitly, and the README is updated.
- [x] SR2 medium (length limits only): a login request with tenant > 64, email > 254 or password > 128 characters gets 422.
- New lows from the recheck: CR7 (the seeder accepts SEED_ADMIN_PASSWORD over 128 characters) and CR8 (no test that a value exactly at each limit is accepted).

## Deferred
- SR2 attempt limiting: moves to the M3 Postgres rate limits (ADR-0018).
- QR1–QR3: deferred to January.
- SR5: not applicable now, because there is no Render service. The Oracle deploy sets `TRUSTED_PROXY_COUNT=1`.
- CR5: resolved. CI run 50675249700 on `911abb3` passed (470 passed, 0 leaks in 52 probes).

## Dependency audit (2026-12-21, report only)
- pip-audit (uv.lock export, --no-deps): no known vulnerabilities. `en-core-web-sm` was skipped because it is a URL requirement.
- npm audit (frontend): 1 low. minimatch 11.0.6–11.0.9 (GHSA-3924-r96c-gp9w), a dev-only transitive dependency of eslint and shadcn (ts-morph). The fix is available with `npm audit fix`.

## Reports
- [Code](review-code.md) · [Security](review-security.md) · [Quality](review-quality.md)
