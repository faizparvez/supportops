Result: PASS
Date: 2026-12-21

Validated on `d34466a` (`feat/03-m2-slim-document-ingestion`; the only uncommitted change is T32's tick in `tasks.md`). Build tasks T1 to T32 are all ticked. T33 to T36 are the workflow steps that follow this one.

## Checks
| Check | Command | Result |
|---|---|---|
| Lint | `venv/Scripts/python -m ruff check .` | Pass: "All checks passed!" |
| Format | `venv/Scripts/python -m ruff format --check .` | Pass: "159 files already formatted" |
| Types | `venv/Scripts/python -m mypy` | Pass: "no issues found in 56 source files" |
| Tests (local, Neon `test` branch) | `venv/Scripts/python -m pytest` | Pass after one rerun: first run `3 failed, 670 passed, 27 skipped in 2536.57s`. All 3 failures were `psycopg.errors.ConnectionTimeout` to Neon (see Problems 3). Rerunning those 3 gave `3 passed in 78.01s`. The 25 extra skips are the "CI only: TEST_SUPERUSER_DATABASE_URL not set" tests, which ran in CI |
| Tests (CI) | run [50763166457](https://github.com/faizparvez/supportops/actions/runs/50763166457), backend job | Pass: `698 passed, 2 skipped in 33.27s`; `Cross-tenant leaks: 0 in 112 probes (PASS)` |
| Wheels | `bash scripts/check_wheels.sh` | Pass: OK for `x86_64-pc-windows-msvc`, `x86_64-manylinux_2_28` and `aarch64-manylinux_2_28` |
| Frontend lint | `npm run lint` | Pass |
| Frontend types | `npm run typecheck` | Pass |
| Frontend tests | `npm test` | Pass: 6 files, 54 tests |
| Frontend build | `npm run build` | Pass: built in 1.12s |
| CI (all jobs) | `gh run view 50763166457` | Pass: Backend, Frontend and Image succeeded. Deploy was skipped, by design (it runs only on `main`) |

### CI evidence (T32)

Run [50763166457](https://github.com/faizparvez/supportops/actions/runs/50763166457) on `d34466a`, started with `gh workflow run ci.yml --ref feat/03-m2-slim-document-ingestion` (workflow_dispatch: a push to a feature branch does not start CI on its own).

| Job | Result |
|---|---|
| Backend (ruff, mypy, pytest) | Pass, 1m30s |
| Frontend (eslint, tsc, vitest, build) | Pass, 25s |
| Image (build, checks, 2g + 512m smokes, GHCR on main) | Pass, 3m47s |
| Deploy (promote to latest, Render deploy hook) | Skipped, by design (runs only on `main`) |

- `698 passed, 2 skipped in 33.27s`. Both skips are M0b's T25 rows (see Problems 2).
- `Cross-tenant leaks: 0 in 112 probes (PASS)`. M1 had 52 probes, so this run has more (AC26).
- `backend/tests/integration/test_real_model.py .`: it ran with `REQUIRE_REAL_MODEL: 1`, which makes a missing model fail the test instead of skipping it (AC24). The test writes "Real-model test: ran, N chunks" to the job summary, which GitHub shows only to signed-in users.
- The log's `fk_chunks_document` violation comes from `test_foreign_keys.py`, which causes it on purpose.
- The only annotations are GitHub's Node 20 deprecation warnings for `docker/*` and `actions/cache`.

### Regressions

- On `main` (CI run 50683436190, `aa09dda`): `474 passed, 2 skipped`, with 52 probes. On this branch: `698 passed, 2 skipped`, with 112 probes. Both runs skip the same two tests, and no test that passed on `main` fails here.
- No new skip hides an M2 gap. The local "CI only" skips are M1 superuser tests, and they passed in CI.

## Acceptance criteria
| AC | Evidence | Result |
|---|---|---|
| AC1 | `test_migrations.py::test_upgrade_downgrade_upgrade` checks the three tables and `vector` in `pg_extension`, and that the extension survives a downgrade | PASS |
| AC2 | `test_rls_catalog.py::test_every_tenant_table_has_rls_enabled_and_forced` (`TENANT_TABLES` includes the three new tables); `test_rls_raw_sql.py::test_app_role_cannot_truncate[documents\|chunks\|jobs]` | PASS |
| AC3 | `test_rls_raw_sql.py::test_statement_without_where_touches_only_the_set_tenant[select/update/delete × documents/chunks/jobs]`, `test_writes_aimed_at_tenant_b_affect_no_rows[...]` and `test_insert_for_another_tenant_is_refused[...]` | PASS |
| AC4 | `test_foreign_keys.py::test_chunk_for_another_tenants_document_is_refused`, `test_job_for_another_tenants_document_is_refused` and `test_deleting_a_document_deletes_its_chunks_and_jobs` | PASS |
| AC5 | `test_ingestion_schema.py::test_chunks_have_an_hnsw_cosine_index`, `test_chunks_have_a_gin_index_on_tsv`, `test_full_text_search_finds_the_refunds_chunk` and `test_second_active_job_for_a_document_is_refused` | PASS |
| AC6 | `test_documents_api.py::test_upload_admin_upload_is_queued_with_session_tenant_and_uploader`, `test_refused_uploads_write_nothing` and `test_seeded_demo_admin_cannot_upload`; `can_upload` is checked in `test_auth_api.py` (upload admin true) and `test_demo_login.py:144` (demo admin false) | PASS |
| AC7 | `test_documents_api.py::test_bad_files_are_refused_and_write_nothing` (415, 422, 413, no rows) and `test_a_file_of_exactly_the_cap_is_accepted` | PASS |
| AC8 | `test_documents_api.py::test_demo_admin_lists_only_veloura_documents` (exactly nine keys) and `test_list_refuses_customers_and_visitors` | PASS |
| AC9 | `test_worker_pipeline.py::test_markdown_reaches_indexed` | PASS |
| AC10 | `test_worker_pipeline.py::test_two_page_pdf_records_pages` | PASS |
| AC11 | `test_worker_pipeline.py::test_bad_pdfs_fail_on_the_first_attempt`, `test_over_the_chunk_cap_fails_without_embedding` and `test_text_with_a_nul_character_is_indexed` | PASS |
| AC12 | `test_worker_leases.py::test_expired_lease_requeues` (including the "killed worker" re-claim) | PASS |
| AC13 | `test_worker_leases.py::test_expired_at_max_fails` and `test_retries_until_max_then_fails` (`documents.error == "Indexing failed after 3 attempts"`, with no exception text). For the "GET /documents" part, see Problems 1 | PASS (API part indirect) |
| AC14 | `test_worker_leases.py::test_stale_worker_completion_is_fenced` (plus `test_stale_worker_failure_is_fenced`) | PASS |
| AC15 | `test_worker_leases.py::test_two_workers_process_each_job_once` | PASS |
| AC16 | `test_worker_pipeline.py::test_reindexing_replaces_chunks` | PASS |
| AC17 | `test_worker_pipeline.py::test_model_mismatch_fails_without_writing` and `test_tenant_with_other_model_chunks_refuses_new_ones` | PASS |
| AC18 | `test_worker_tenants.py::test_one_drain_indexes_every_tenant_into_its_own_rows`; `test_worker_command_guard.py::test_without_app_database_url_it_exits_1_and_builds_no_engine` and `test_the_jobs_package_only_reads_the_app_database_url` | PASS |
| AC19 | `test_worker_lifespan.py::test_an_upload_wakes_the_lifespan_worker` (`filterwarnings("error::RuntimeWarning")`, with no "Task was destroyed" warning in the log) and `test_a_failing_first_poll_does_not_stop_later_jobs`; `test_no_database.py::test_without_a_database_the_worker_is_never_built` (factory never called, `/health` 200 in under 5 s) | PASS |
| AC20 | `test_worker_command.py::test_drain_processes_every_job_and_exits_0`; `test_real_model.py` also runs `python -m supportops.jobs --drain` as a subprocess | PASS |
| AC21 | `test_worker_loop.py::test_nothing_claimed_waits_for_the_poll_interval`, `test_a_claimed_job_loops_without_sleeping`, `test_wake_cuts_the_sleep_short` and `test_an_exception_is_logged_and_the_loop_goes_on` | PASS |
| AC22 | `test_spike.py::test_spike_off_imports_no_heavy_modules` (`HEAVY_MODULES` lists the R31 modules: fastembed, onnxruntime, pypdf, langchain_text_splitters, langchain_core, …) | PASS |
| AC23 | `test_seed_documents.py::test_seed_and_drain_indexes_every_document` (six indexed, at most 300 chunks, reseeding adds no job, chunk IDs unchanged), `test_a_changed_document_is_requeued_alone`, `test_a_failed_document_is_requeued` and `test_a_document_with_an_active_job_is_left_alone` | PASS |
| AC24 | `test_real_model.py::test_real_model_indexes_the_seed_corpus` passed locally (models in `.models/`) and in CI with `REQUIRE_REAL_MODEL: 1`, so CI could not skip it | PASS |
| AC25 | Vitest: 54 passed, including `AdminPage.test.tsx` and `LoginPage.test.tsx` (T28, T29) | PASS |
| AC26 | CI: `Cross-tenant leaks: 0 in 112 probes (PASS)` (M1: 52); `test_repository_isolation.py::test_every_repository_function_has_a_probe` | PASS |
| AC27 | `test_m1_repo_acceptance.py::test_every_setting_is_named_in_env_example[...]` and `test_config.py::test_m2_variable_documented_in_env_example[...]`; `check_wheels.sh` OK ×3. R40 manual checklist: roadmap "Oracle migration (after M2)" with its reason (`docs/02-roadmap.md:107-109`) and the M0b revised line (`:61`); dated 2026-12-21 "Revised" lines in ADR-0004, ADR-0006 and ADR-0023 (`:6`, `:6`, `:11`); architecture `jobs` has no `heartbeat_at`, and `documents` has no `progress` (`docs/01-architecture.md:113`, `:128`, `:294`); README has the worker and model commands (`:77-78`, `:99`) and "Nothing is hosted yet" (`:156`); CLAUDE.md "Current state" and "Commands" are updated; `docs/04-resume-map.md` has the M2 paths (`:14`, `:15`, `:61`) | PASS |
| AC28 | `tasks.md`: T4 (Red) comes before T6 and T7, T8 (Red) before T9 and T10, T15 (Red) before T16 and T17, and T21 (Red) before T22. Every check in `scripts/check.sh` passes (above) | PASS |

## Problems
1. AC13's last clause ("`GET /documents` shows that message and not the exception text") has no single API-level test. `test_worker_leases.py:109-110` asserts the generic message on the `documents.error` row. `api/documents.py:55` exposes `error` (that column), and `test_documents_api.py::test_demo_admin_lists_only_veloura_documents` pins the nine keys, so `last_error` can't leak. The criterion holds when you combine the two, but `/test-feature` should add one test that fails a document and reads it back through `GET /documents`.
2. `backend/tests/unit/test_m0b_repo_acceptance.py:493` and `:524` skip with "T25 pending: Render … recorded in ADR-0023 after merge". This spec records that no Render service was ever created, so these skips can never turn green. They predate this branch (main skips them too) and are not a regression, but the Oracle feature should retarget or retire them.
3. Locally, `test_cleanup.py::test_only_expired_demo_users_and_their_orders_go`, `test_cleanup.py::test_a_failing_tenant_does_not_stop_the_others` and `test_repository_isolation.py::test_tenant_b_is_unreachable_with_tenant_a_argument[users.delete_expired_demo_users]` failed with `psycopg.errors.ConnectionTimeout` to the Neon `test` endpoint during a 42-minute run. All three passed on rerun and in CI. The cause is the environment (network latency to ap-southeast-1), not the code.
