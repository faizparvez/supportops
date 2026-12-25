Verdict: APPROVED WITH SUGGESTIONS
Reviewed-hash: ed150f7d54081feb89a3f8007d46c546aedfabfd
Date: 2026-12-25

## Must fix (critical and high)
- None.

## Suggestions (medium)
- [x] CR1 medium: the new gap test file failed `ruff format --check`. Fixed: `ruff format --check .` passes.
- [x] CR2 medium: `deploy.sh` does not require `SITE_DOMAIN`; a missing value ends in a misleading exit 6. Fixed: exit 3 before any docker call, with a test.
- [x] CR3 medium: two rollback branches had no test. Fixed: tests for an unhealthy redeploy of the current SHA (exit 6) and a failed `up` for a new SHA (exit 5).
- [x] SR1 medium: the deploy SSH key was a repo-wide secret. Fixed: `environment: production` (main only) on the deploy job; runbook step 9, ADR-0025 and repo tests updated.
- [x] QR1 medium `backend/tests/unit/test_azure_deploy_repo_acceptance.py:450-482`: `test_adr0023_diff_only_adds_lines` made a one-off rule permanent. Fixed: test removed; the status-line test stays.

The lows were deliberately skipped (see the reports). Recheck 2026-12-25: all fixed, no new critical or high (review-code.md).

## Reports
- [Code](review-code.md) · [Security](review-security.md) · [Quality](review-quality.md)
