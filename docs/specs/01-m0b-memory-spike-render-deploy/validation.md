Result: PASS
Date: 2026-12-17

Validated at `50ed52b` (branch `feat/01-m0b-memory-spike-render-deploy`). The latest green CI run, 49881003901, is on `4b6deb9`. `50ed52b` changes only docs (ADR-0023 and tasks.md), so the CI evidence applies to HEAD's code.

All build tasks (T1 to T20, T12a, T16a, T19a) are ticked. T21 to T24 are workflow steps (this is T21). T25 is the post-merge author step, so AC16, AC18, AC24 and the Render parts of AC17 and AC19 are **pending (T25)**, as tasks.md expects.

## Checks
| Check | Command | Result |
| --- | --- | --- |
| Full CI script | `bash scripts/check.sh` | pass (exit 0) |
| Lint | `venv/Scripts/python -m ruff check .` | pass: "All checks passed!" |
| Format | `venv/Scripts/python -m ruff format --check .` | pass: 51 files already formatted |
| Types | `venv/Scripts/python -m mypy` | pass: no issues in 14 source files |
| Tests (unit + integration) | `venv/Scripts/python -m pytest` | pass: 32 passed, 0 skipped (integration ran against `TEST_DATABASE_URL`) |
| Wheel check | `bash scripts/check_wheels.sh` | pass: OK for `x86_64-pc-windows-msvc`, `x86_64-manylinux_2_28` and `aarch64-manylinux_2_28` |
| Locked sync | `export UV_PROJECT_ENVIRONMENT=venv && uv sync --locked` | pass (exit 0) |
| Frontend lint | `npm run lint` | pass |
| Frontend types | `npm run typecheck` | pass |
| Frontend tests | `npm test` | pass: 2 passed |
| Frontend build | `npm run build` | pass |
| CI on branch | `gh run view 49881003901` | pass: backend, image and frontend succeeded; deploy skipped (not `main`) |

## Acceptance criteria
| AC | Evidence | Result |
| --- | --- | --- |
| AC1 | `grep -n 512 docs/adr/0023-*.md`: lines 26 and 77 give "512 MB RAM and 0.1 CPU, confirmed (source: Render dashboard, instance type, checked 2026-12-15)"; line 80 gives the "460.8 MiB" threshold. `grep docs/free` finds no RAM/CPU attribution. | pass |
| AC2 | `uv sync --locked` exits 0 locally. `check_wheels.sh` prints three `OK` lines. The CI backend job (which runs sync + wheel check) is green in run 49881003901. | pass |
| AC3 | Re-running `bash scripts/download_models.sh` logs `skipping BAAI/bge-small-en-v1.5 (present)` and `skipping Xenova/ms-marco-MiniLM-L-6-v2 (present)`, exit 0. The empty-dir run is proven by the CI image build, which runs the script into an empty `/app/.models` (run 49881003901 build succeeded). It was also checked in T12. | pass |
| AC4 | Run 49881003901, "Smoke under 2g, reranker on (gating)": `smoke_container.sh` passes `-e HF_HUB_OFFLINE=1` (line 91) and mounts no volume. The log says "ok: reranker init and rerank step match RERANKER_ENABLED=true" and "ok: every init and workload status is ok or skipped". | pass |
| AC5 | Same 2g run: "every init and workload status is ok", "steps not tied to the reranker are ok (db included)", "every ok workload step has a numeric duration_ms". `/health` was `{"status":"ok","db":"ok"}`. | pass |
| AC6 | Run 49881003901, "Smoke under 512m, reranker off": "reranker init and rerank step match RERANKER_ENABLED=false", "reranker_enabled matches the flag", other steps ok. Unit test `test_reranker_disabled_skips_rerank` passes. | pass |
| AC7 | Both passing CI smokes: "rss_* and app_init_seconds are numbers", "cgroup_* are numbers or null". 2g row: 251.8 / 572.3 / 588.2 / 588.2 MiB, `app_init_seconds=2.5`. | pass |
| AC8 | `test_spike.py::test_spike_report_is_cached` passes. | pass |
| AC9 | `test_spike.py::test_spike_disabled_returns_404` and `test_spike_off_imports_no_heavy_modules` pass. | pass |
| AC10 | `test_spike.py::test_spike_step_error_is_sanitised` passes. It also passes after the integration tests in the full run (T12a fix). | pass |
| AC11 | `test_config.py::test_spike_settings_defaults`, `test_spike_settings_parse_from_env`, `test_onnx_threads_zero_is_rejected` and 4x `test_spike_variable_documented_in_env_example[...]` pass. `.env.example` lines 20 to 26 list all four. | pass |
| AC12 | Run 49881003901: `platform=linux/amd64`, `uid=10001`. Smokes run with `-e PORT=8080` and `/health` answered on 8080. | pass |
| AC13 | CI: "ok: no .env, venv/ or frontend/ in /app". Repo: `git ls-files` hits for `neon.tech` / `api.render.com/deploy` are placeholders only (`.env.example`, README link, `test_engine.py` fake `ep-x.neon.tech`, spec docs). The real URLs exist only in `.env`, which `.gitignore:20` ignores. | pass |
| AC14 | Run 49881003901 image job green. Summary rows: 2g `| ci 2g (onnx_threads=1) | true | 251.8 | 572.3 | 588.2 | 588.2 | 515.0 | 114.9% | 114.9% | FAIL |`, 512m on `OOM-killed before /health`, 512m off `493.1 ... 96.3% FAIL`. Uncompressed size: 356.1 MiB. 2g run logged `OOMKilled=false`. See Problem 2 for the "feature PR" wording. | pass |
| AC15 | `HF_HUB_OFFLINE=1 MODELS_DIR=<empty tmp> venv/Scripts/python -m pytest -m "not integration"`: 29 passed. | pass |
| AC16 | Post-merge Render deploy (T25). | pending (T25) |
| AC17 | Local half: with the server started using `SPIKE_ENABLED=true`, `bash scripts/measure_rss.sh http://localhost:8000 local --header` printed a header and `| local | true | n/a ... | N/A |`, exit 0. The server was stopped afterwards. Render half pending. | partial: local pass, Render pending (T25) |
| AC18 | Render cold start (T25). The script itself works locally: `cold_start_seconds=0.6 utc=2026-12-16T19:29:33Z`, exit 0. | pending (T25) |
| AC19 | ADR-0023 "Measurements (M0b)" (line 93) has the CI rows (runs 49863118740 / `5c0c358` and 49881003901 / `4b6deb9`), a Render reranker-on row "not run: OOM-killed in CI at 512 MiB" (line 125), uncompressed size 356.1 MiB, dates and SHAs, and the decision sentence quoting the trigger and ending "Oracle planned before M2" (line 129). Still pending: the Render reranker-off row, cold-start median, compressed size. | partial: CI part pass, Render part pending (T25) |
| AC20 | README lines 134 to 136 list `download_models.sh`, `measure_rss.sh` and `measure_cold_start.sh`. The `docs/04-resume-map.md` M0b rows (62, 63) have real paths and no `…`. | pass |
| AC21 | `test_health.py::test_health_answers_within_5s_when_db_hangs` passes. ADR-0023 line 68 states `connect_timeout=3` and `asyncio.timeout(4)`. | pass |
| AC22 | `grep multi-arch docs/adr/0022-*.md` finds nothing. Line 26: "a `linux/amd64` image build and container smoke test ...; `arm64` added with an Oracle switch". | pass |
| AC23 | `test_render_yaml.py::test_render_yaml` passes. `render.yaml` has `plan: free` and `healthCheckPath: /health`, and `DATABASE_URL`, `SPIKE_ENABLED` and `RERANKER_ENABLED` use `sync: false` with no value. | pass |
| AC24 | Render `app_init_seconds` (T25). ADR-0023 line 127 already holds the "paid on every cold start" note as pending. | pending (T25) |

Regressions: none. No test file from `main` was changed destructively (only additions, +365 lines). The only skip path is the conftest integration skip without `TEST_DATABASE_URL`, and it did not trigger: all 3 integration tests ran.

## Problems
1. Stale smoke description after the 2026-12-17 amendment (doc drift, not blocking):
   - `docs/adr/0022-ci-github-actions.md:26` still says the smoke runs under a "512 MiB cap, ... reranker on and off".
   - `docs/adr/0023-deployment-render-oracle.md:86` says CI "smoke-tests it under `--memory 512m --memory-swap 512m` ... reranker on and off".
   - The CI job name at `.github/workflows/ci.yml:87` is "Image (build, checks, 512m smoke, GHCR on main)".

   In fact the gate is the 2g reranker-on run, and the 512m runs are report-only (R15, R16). The likely cause is that T16a and T19a updated the measurements but not these earlier sentences.
2. AC14 says "green on the feature PR". No PR exists yet, because `/ship-feature` creates it. The evidence comes from the `workflow_dispatch` run 49881003901 on the branch, as T16 planned. The PR's own CI run should be confirmed green at ship time.
