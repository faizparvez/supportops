---
name: project-review-patterns
description: Recurring issues and confirmed conventions seen in SupportOps code reviews (spike/deploy, bash scripts, ADR drift, T25-style deferred ACs)
metadata:
  type: project
---

Confirmed conventions (feature 01, M0b, reviewed 2026-12-19):
- Post-merge author steps (e.g. T25) legitimately defer ACs; spec/tasks/validation agree, and repo tests use `pytest.skip` until the ADR drops `_pending (T25)_`. Mark such ACs "Pending", not unmet.
- Diff files under `.claude/sdd/tmp/` exceed 256KB because of `uv.lock`; grep `^diff --git` for file offsets and read ranges, skip uv.lock.
- Settings injection: `create_app(settings)` sets `app.state.settings`, but `db/engine.get_engine()` still uses global `get_settings()` (half-done seam).
- Acceptance tests are text/regex checks on ci.yml, Dockerfile, render.yaml, ADRs; bash scripts tested via local fake HTTP server and stub `docker` on PATH.

Recurring issues to check first:
- Calls made outside the guarded `run_step` wrapper (e.g. URL conversion) that can crash startup despite a "never crash" requirement.
- Bash scripts with `set -e` and a "report-only, always exit 0" mode: commands not routed through the `fail` helper break that contract.
- ADR drift after spec amendments: header "Revised" lines and older sentences aren't updated when the decision bullets are.

**Why:** these recurred, or were narrowly missed, in M0b, and later milestones reuse the same patterns.
**How to apply:** check these first in future reviews. See [[project-review-patterns]].
