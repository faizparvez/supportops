---
name: project-review-patterns
description: Recurring issues and confirmed conventions seen in SupportOps code reviews (spike/deploy, bash scripts, ADR drift, deferred ACs, M1 isolation/auth patterns)
metadata:
  type: project
---

Confirmed conventions (feature 01, M0b, reviewed 2026-12-19):
- Post-merge author steps (e.g. T25) legitimately defer ACs; spec/tasks/validation agree, and repo tests use `pytest.skip` until the ADR drops `_pending (T25)_`. Mark such ACs "Pending", not unmet.
- Diff files under `.claude/sdd/tmp/` exceed 256KB because of `uv.lock`; grep `^diff --git` for file offsets and read ranges, skip uv.lock.
- Acceptance tests are text/regex checks on ci.yml, Dockerfile, render.yaml, ADRs; bash scripts tested via local fake HTTP server and stub `docker` on PATH.

Confirmed conventions (feature 02, M1, reviewed 2026-12-21):
- Settings seam is closed: `create_app(settings)` -> `app.state.database = open_database(settings)`; API uses only `APP_DATABASE_URL`. DB URLs and secrets are `SecretStr`.
- Isolation tests: `run_probe` + `LeakCounter`, inspect-based coverage test over `db/repositories/`; superuser-only tests (AC8, orphan checks, role changes) skip locally and run only in CI.
- CSRF is an app-wide FastAPI dependency; `set_config` allowed only in `db/session.py` (source test).
- Code quality was high (no critical/high in M1); findings were edge/error paths.

Confirmed conventions (feature 03, M2 ingestion, reviewed 2026-12-21):
- Worker = `jobs/worker.py` (claim/prepare/complete/record_failure public for lease tests); fence_job first in every finishing tx. Fake embedder `test/fake-384` with salt.
- Upload cap = router `max_body_size` (cap + 64 KiB) plus route `read(cap+1)`; tests use SMALL_CAP=100 so only the route check is exercised.
- No critical/high again; findings were empty-input edge (whitespace md -> indexed, 0 chunks) and untested limits.
- Recheck 2026-12-21: CR1/CR2/QR2 all fixed with regression tests (author mutation-checks router-limit tests). Fix summaries in review.md were accurate.

Confirmed conventions (feature 04, M3 RAG chat, reviewed 2026-12-24):
- Chat turn = `chat/handler.py::answer_turn` (async generator of typed events) behind `api/chat.py`; chain = `BudgetedModel` wrappers in `.with_fallbacks()`; `LlmCallTracker` owns reservations + the one `llm_calls` row; cleanup in `finally` under `anyio.CancelScope(shield=True)`.
- All limits = `ratelimit/counters.py::try_increment` upsert on `rate_counters` (no RLS). Fakes: FakeEmbedder(error=...), FakeReranker, ScriptedChatModel.
- No critical/high again. Findings: generator paths that catch only named exceptions (stream ends with no `error` event), untested `internal` error path, empty model answer.
- Recheck 2026-12-24: CR1/CR2/SR1 fixed with tests, but the CR2 test covered only the branch named in the user's instruction, not the retrieval branch the review cited. Check that regression tests cover the exact branch named in the finding.

Confirmed conventions (feature 05, Azure VM deploy, reviewed 2026-12-25):
- Deploy = `deploy/deploy.sh` (forced-command SSH, SHA only), tested by `test_deploy_script.py` with stub docker/curl on PATH (STUB_RUNNING models the live container). VM-only ACs are manual evidence in tasks.md T22/T23; after-merge ACs are "pending".
- No critical/high again. Findings: untested rollback branches added "during build", a config file validated for allowed keys but not required ones (SITE_DOMAIN), an uncommitted test file failing ruff format, no job timeout on a never-cancel group.
- Recheck 2026-12-25: CR2/CR3/QR1/SR1 all fixed with targeted tests. Deploy secrets now live in the `production` environment (main-only branch policy); a repo test enforces that no job outside `deploy` reads them.

Recurring issues to check first:
- Behaviour "amended during build" (see design.md) often lacks its own test: check each amendment has one.
- test-report.md lists lint/format failures on new files: check them, since CI runs `ruff format --check .`.
- Async-generator handlers that catch only specific exception classes: check that every path still ends with the promised terminal event.
- "Empty after processing" inputs: one source type guarded (PDF NO_TEXT), the other not.
- Two-layer limits where tests only hit the inner layer (router limit untested).
- Calls made outside the guarded wrapper that can crash startup despite a "never crash" requirement.
- Bash scripts with `set -e` and a "report-only, always exit 0" mode: commands not routed through the `fail` helper break that contract.
- ADR drift: header "Revised" lines, older sentences, design.md code blocks, AND unchanged code comments citing a superseded ADR (M1: main.py CORS comment still cites ADR-0012).
- Fixes often land in code without the regression test the review suggested; check the test exists (M1's repr fix did have one).
- Exception guards that catch one narrow class where other classes can be raised.
- Loops over tenants/items with one shared try: one failure skips the rest (M1 cleanup).
- validation.md/test-report.md often predate the last commits; check which commit they cover and flag CI-only tests that never ran.
- Rechecks: the diff is still the whole branch (>256KB) and the fixes are often uncommitted, so read the changed files directly.
- A new input limit (e.g. login password max 128) that is not mirrored where the value is created (the seeder): check both ends.
- Diff line numbers != file line numbers: convert using the `@@ +N` hunk header (or grep the file) before citing.

**Why:** these recurred, or were narrowly missed, in M0b and M1, and later milestones reuse the same patterns.
**How to apply:** check these first in future reviews.
