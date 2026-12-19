## Test report: 01-m0b-memory-spike-render-deploy
Command (targeted): `venv/Scripts/python -m pytest backend/tests/unit/test_m0b_spike_acceptance.py backend/tests/unit/test_m0b_health_acceptance.py backend/tests/unit/test_m0b_repo_acceptance.py backend/tests/unit/test_m0b_scripts_acceptance.py -q`
Command (full, everything CI runs): `bash scripts/check.sh`

| Run | Total | Passed | Failed | Errors | Skipped |
|---|---|---|---|---|---|
| Targeted (first run) | 113 | 110 | 1 | 0 | 2 |
| Full suite (first run) | 145 | 142 | 1 | 0 | 2 |
| `scripts/check.sh` after the fixes | 145 | 143 | 0 | 0 | 2 |

Status: PASSING. `scripts/check.sh` exits 0: ruff, ruff format, mypy, pytest with integration tests against the Neon test branch, wheel check, and frontend lint, typecheck, tests and build all pass.

### Fixed since the first run

**test_readme_deploy_section_describes_2g_gate_and_report_only_smokes** (`backend/tests/unit/test_m0b_repo_acceptance.py`)
- Was: a docs gap. The README Deploy section still described two smokes under 512 MiB, but R15, R16 and R24 were amended on 2026-12-17.
- Fix: README.md (the Deploy and CI sections) now says three things:
  - the `--memory 2g` reranker-on smoke is the CI gate;
  - the two 512 MiB smokes (reranker on and off) are report-only and record `OOM-killed` in the job summary;
  - ADR-0023's trigger fired, so an Oracle Always Free deploy is planned before M2.
- No code or test change was needed.

**ruff format nit:** `ruff format` was applied to `test_m0b_spike_acceptance.py`. It joined one def line and changed nothing else.

### Skips (intentional, spec T25)
Both skip reasons now name T25 and its location, as shown by `pytest -rs`:
- `test_adr0023_render_measurements_recorded`: "T25 pending: Render memory, cold-start and image-size rows are recorded in ADR-0023 after merge (docs/specs/01-m0b-memory-spike-render-deploy/tasks.md T25)"
- `test_adr0023_render_app_init_seconds_recorded`: "T25 pending: Render app_init_seconds is recorded in ADR-0023 after merge (docs/specs/01-m0b-memory-spike-render-deploy/tasks.md T25)"

They start running on their own once ADR-0023 no longer contains `_pending (T25)_`.

### Warnings
- Possible flake: `backend/tests/integration/test_db.py::test_check_db_ok_against_real_database` failed once in the first `check.sh` run. It raised `TimeoutError` from the `/health` DB ping timeout, most likely because the Neon test branch was waking from scale-to-zero. It passed on an immediate rerun (3/3), and the second full `check.sh` run was green. Watch it in CI. If it repeats, add a warm-up query to the integration fixtures. Do not raise the production timeout (AC21).
- Integration tests ran in this pass: `TEST_DATABASE_URL` was set.

Verdict: ready for code review.
