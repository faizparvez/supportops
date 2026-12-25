## Test report: 05-azure-vm-deploy

Command: `venv/Scripts/python -m pytest -m "not integration" backend/tests/unit/test_azure_deploy_gap_acceptance.py backend/tests/unit/test_azure_deploy_repo_acceptance.py backend/tests/unit/test_deploy_script.py backend/tests/unit/test_spa.py backend/tests/unit/test_m0b_repo_acceptance.py -rs --durations=8 -p no:cacheprovider`

| Total | Passed | Failed | Errors | Skipped |
|---|---|---|---|---|
| 259 | 257 | 0 | 0 | 2 |

Status: ALL PASSING

Run on Windows 11, Python 3.13.14, at HEAD a046251 plus the uncommitted working-tree files (including `test_azure_deploy_gap_acceptance.py`). Duration 40.30 s.

### Scope and regression evidence

- Only the five unit files above were run. The full suite and integration tests were not run, as instructed.
- Regression evidence, as supplied with the task and not re-checked here: CI run 51748722959 on commit a046251 was green for the full suite (1360 passed, 3 skipped, leaks 0/164). That run does not include the uncommitted gap test file.
- The live VM, supportops.me and other network hosts were not contacted. So this run says nothing about the criteria that need the VM or the first deploy.

### Failures

None.

### Lint and format (new gap test file only)

| Check | Result |
|---|---|
| `venv/Scripts/python -m ruff check backend/tests/unit/test_azure_deploy_gap_acceptance.py` | pass ("All checks passed!") |
| `venv/Scripts/python -m ruff format --check backend/tests/unit/test_azure_deploy_gap_acceptance.py` | **fail** (exit 1, 1 file would be reformatted) |

- Classification: test bug (style only, no spec criterion is involved and no assertion is affected).
- Where: `backend/tests/unit/test_azure_deploy_gap_acceptance.py:76` and `:111`. Two statements are wrapped over several lines but fit on one.
- Effect: CLAUDE.md lists `ruff format --check .` among the backend checks CI runs, so committing the file as it is would be expected to fail that check.
- Fix (test-writer or author): `venv/Scripts/python -m ruff format backend/tests/unit/test_azure_deploy_gap_acceptance.py`. Nothing was changed by this run.

### Warnings

- 2 skips, both in `backend/tests/unit/test_m0b_repo_acceptance.py` (lines 466 and 497): "T25 pending", waiting for Render memory, cold-start, image-size and `app_init_seconds` rows in ADR-0023. Spec 05 R22 removes Render and R27 leaves ADR-0023's earlier text unchanged, so these rows are unlikely ever to be filled. They hide no spec 05 gap (R30 / AC28 measurements go in ADR-0025), but the two tests look stale.
- Slowest tests are in `test_deploy_script.py` (up to 3.66 s each). No failures or flaky behaviour seen in this single run.

Verdict: needs fixes (formatting of the new test file only; all tests pass)
