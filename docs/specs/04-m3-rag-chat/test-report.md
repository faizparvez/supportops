## Test report: 04-m3-rag-chat
Command: `venv/Scripts/python -m pytest` (full backend suite, resumed in batches, see below); `venv/Scripts/python -m ruff check .`; `venv/Scripts/python -m ruff format --check .`; `venv/Scripts/python -m mypy`; in `frontend/`: `npm run lint`, `npm run typecheck`, `npm test`

| Suite | Total | Passed | Failed | Errors | Skipped |
|---|---|---|---|---|---|
| Targeted backend (2 new files) | 34 | 34 | 0 | 0 | 0 |
| Targeted frontend (`ChatPage.acceptance.test.tsx`) | 3 | 3 | 0 | 0 | 0 |
| Full backend | 1208 | 1173 | 0 | 0 | 35 |
| Full frontend (10 files) | 83 | 83 | 0 | 0 | 0 |

The targeted tests are included in the full totals.

Status: ALL PASSING

Ruff check, ruff format check (233 files), mypy (87 source files), ESLint and `tsc -b` all pass.

### How the full backend run was done
The single `pytest` run was stopped by the system's low-memory reaper, not by a test. It had finished every integration file up to `test_m2_acceptance.py` (205 tests: 200 passed, 5 skipped, read from the progress output) and part of `test_m3_acceptance.py`. The run was resumed from that file in batches, one at a time, with `-rfEs -q --tb=short` and the file paths given explicitly:

| Batch | Files (under `backend/tests/`) | Passed | Skipped |
|---|---|---|---|
| Before the stop | `integration/test_abstain.py` to `test_m2_acceptance.py` | 200 | 5 |
| A | `test_m3_acceptance.py` to `test_real_model.py` | 47 | 0 |
| B | `test_repository_isolation.py`, `test_retriever.py` | 65 | 28 |
| C | `test_rls_catalog.py` to `test_worker_tenants.py` | 124 | 0 |
| Unit | `unit/` | 737 | 2 |

The batch totals add up to the 1208 collected tests. The suite has therefore not completed as one process in this session.

### Failures
None. No test bugs showed up in the new tests (fixtures, imports and selectors all resolved).

### Warnings
- 33 of the 35 skips need `TEST_SUPERUSER_DATABASE_URL`, which only CI sets: 28 in `test_repository_isolation.py`, 3 in `test_app_role.py`, 1 in `test_cleanup.py`, 1 in `test_m1_acceptance.py`. These include the checks that repository filters separate tenants without RLS, so that layer is not verified by this local run.
- 2 skips in `unit/test_m0b_repo_acceptance.py` (lines 493 and 524) are the pending M0b task T25 (Render measurements in ADR-0023). They are unrelated to M3.
- Slow tests, all passing: `test_two_workers_process_each_job_once` (33 s), `test_real_model_indexes_the_seed_corpus` (36 s), three setups in `test_seed_documents.py` (29 to 31 s each). Batch C took almost 10 minutes.
- No warnings summary appeared in the resumed batches or the targeted run. The stopped run never reached its summary, so warnings from its first 205 tests were not seen.
- The new tests passed on their first run, so none of them has been seen failing. A pass alone does not show that they would catch a regression.
- Not run, because the task did not ask for them: `eval.run --suite deterministic`, `npm run build` and `bash scripts/check.sh` (named in AC41).

Verdict: ready for code review
