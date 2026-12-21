## Code review: 03-m2-slim-document-ingestion
Verdict: APPROVED WITH SUGGESTIONS

Reviewed the branch diff (`.claude/sdd/tmp/03-m2-slim-document-ingestion.diff`) against spec.md, design.md, ADR-0004, ADR-0006, ADR-0009, ADR-0013 and ADR-0023. Line numbers are file lines, not diff lines. The CSRF test change (`test_csrf.py::test_every_unsafe_route_accepts_the_right_token`, now `(status, body) != (403, REJECTED)`) was mutation-tested by the caller before this review: it still fails when `require_csrf` rejects every unsafe request, and the rejection tests fail when the check is removed. It was not re-run here.

### Acceptance criteria
| AC | Met? | Code | Test |
|---|---|---|---|
| AC1 | Yes | `migrations/versions/20261221_0003_documents_chunks_jobs.py` `upgrade`/`downgrade` | `test_migrations.py` (changed) |
| AC2 | Yes | 0003 RLS loop and GRANT without TRUNCATE | `test_rls_catalog.py` (catalog-driven), `test_rls_raw_sql.py::test_app_role_cannot_truncate` via `TENANT_TABLES` |
| AC3 | Yes | 0003 `tenant_isolation` policy, `USING` + `WITH CHECK` | `test_rls_raw_sql.py` (new `insert_for_b` branches) |
| AC4 | Yes | Composite FKs `fk_chunks_document`, `fk_jobs_document` with CASCADE | `test_foreign_keys.py::test_chunk_for_another_tenants_document_is_refused`, `..._job_...`, `test_deleting_a_document_deletes_its_chunks_and_jobs` |
| AC5 | Yes (see CR4) | HNSW and GIN indexes, `uq_jobs_one_active` | `test_ingestion_schema.py` |
| AC6 | Yes | `api/documents.py::upload_document` (tenant and uploader from `Principal`), `api/auth.py` `can_upload` | `test_documents_api.py::test_upload_admin_upload_is_queued_with_session_tenant_and_uploader` (forged fields), `test_refused_uploads_write_nothing` (4 cases incl. missing CSRF), `test_seeded_demo_admin_cannot_upload`, `test_auth_api.py`, `test_demo_login.py` |
| AC7 | Yes (see CR2) | `ingestion/filetypes.py`, route's `read(cap + 1)`, router `max_body_size` | `test_documents_api.py::test_bad_files_are_refused_and_write_nothing`, `test_a_file_of_exactly_the_cap_is_accepted`, `unit/test_filetypes.py` |
| AC8 | Yes | `list_documents` (named columns only), `DocumentOut` | `test_demo_admin_lists_only_veloura_documents` (exact key set), `test_list_refuses_customers_and_visitors` |
| AC9 | Yes | `Worker.claim/prepare/complete`, `chunking.py` | `test_worker_pipeline.py::test_markdown_reaches_indexed` |
| AC10 | Yes | `loaders.load_pdf_pages`, `_pdf_pieces` | `test_two_page_pdf_records_pages`, `unit/test_loaders.py` |
| AC11 | Yes | `loaders.py` catch-all → fixed messages; chunk cap in `split_document` | `test_bad_pdfs_fail_on_the_first_attempt`, `test_over_the_chunk_cap_fails_without_embedding`, `test_text_with_a_nul_character_is_indexed` |
| AC12 | Yes | `Worker.expire_leases`, `jobs.expire_job` | `test_worker_leases.py::test_expired_lease_requeues` (backoff blocks the claim, then another worker indexes it, attempts 2) |
| AC13 | Yes | `expire_leases` at max; `record_failure` generic path | `test_expired_at_max_fails`, `test_retries_until_max_then_fails`, `test_m2_acceptance.py::test_retries_exhausted_upload_lists_generic_message_without_exception_text` |
| AC14 | Yes | `jobs.fence_job` first in `complete`/`record_failure`; `LeaseLost` rolls back | `test_stale_worker_completion_is_fenced` (salted embeddings prove whose chunks survive), `test_stale_worker_failure_is_fenced` |
| AC15 | Yes | `claim_next_job` `FOR UPDATE SKIP LOCKED`, `new_worker_id` | `test_two_workers_process_each_job_once` |
| AC16 | Yes | `replace_chunks` inside the fenced transaction | `test_reindexing_replaces_chunks` |
| AC17 | Yes | `prepare` model and length checks; `other_model_exists` inside the fence | `test_model_mismatch_fails_without_writing`, `test_tenant_with_other_model_chunks_refuses_new_ones` |
| AC18 | Yes | Per-tenant `tenant_session`; `jobs/__main__.py` refuses without `APP_DATABASE_URL` | `test_worker_tenants.py`, `unit/test_worker_command_guard.py`, the package grep test |
| AC19 | Yes | `main.py` lifespan, `Worker.wake`, `run_forever` | `test_worker_lifespan.py` (60 s poll, indexed within 10 s; failing first poll), `unit/test_no_database.py` |
| AC20 | Yes | `jobs/__main__.py --drain` | `test_worker_command.py::test_drain_processes_every_job_and_exits_0` |
| AC21 | Yes | `run_forever` (clear before poll, wait on event) | `unit/test_worker_loop.py` (5 tests incl. a wake during a job) |
| AC22 | Yes | Lazy imports in `loaders.py`, `chunking.py`, `embedder.py` | `unit/test_spike.py` (changed `HEAVY_MODULES`) |
| AC23 | Yes | `seeder._seed_documents` | `test_seed_documents.py` (4 tests), `unit/test_seed_data.py`, `test_seeder.py` |
| AC24 | Yes | `FastembedEmbedder`; CI `REQUIRE_REAL_MODEL` | `test_real_model.py`, CI run 50801560406 shows it ran |
| AC25 | Yes | `DocumentList.tsx`, `UploadForm.tsx`, `lib/errors.ts`, `client.ts` | `AdminPage.test.tsx`, `client.test.ts`, `LoginPage.test.tsx` |
| AC26 | Yes | New probes | `test_repository_isolation.py`; CI "0 in 112 probes" |
| AC27 | Yes | `config.py`, `.env.example`, R40 docs and ADR "Revised" lines | `unit/test_config.py`; wheels and docs checked in validation.md |
| AC28 | Yes | tasks.md order | `scripts/check.sh` (validation.md, CI) |

### Findings
| ID | Severity | File:line | Finding | Why it matters | Fix |
|---|---|---|---|---|---|
| CR1 | medium | `backend/src/supportops/ingestion/chunking.py:76-78`, `backend/src/supportops/jobs/worker.py:235-236` | A Markdown upload with no real text (for example only spaces and newlines, which passes `detect_source_type` because it is non-empty valid UTF-8) produces zero chunks. `embed([])` returns `[]`, the length check passes, and `complete` marks the document `indexed` with 0 chunks. The PDF path raises `NO_TEXT` in the same situation. | R24 says "a document with no text after extraction" is a document error. Here the admin sees "Indexed", but nothing is searchable and no error is shown, and PDF and Markdown behave differently. | In `split_document`, raise `DocumentError(errors.NO_TEXT)` when `kept` is empty, whatever the source type. Add a pipeline test with `b"   \n\n"` as `.md`. |
| CR2 | medium | `backend/src/supportops/main.py:91-94`; `backend/tests/integration/test_documents_api.py:25,201` | Nothing tests R9's "the server shall stop reading once the cap is passed". With `SMALL_CAP = 100`, the router limit is 100 + 64 KiB, so the 101-byte 413 case only exercises the route's own `read(cap + 1)` check. | If someone drops `max_body_size=` from `include_router`, every test still passes, even though Starlette would again spool a body of any size before the route refuses it. That is exactly what design "Alternatives 2" rejected. | Add a case that posts a body larger than `SMALL_CAP + MULTIPART_OVERHEAD_BYTES` and expects 413 with no rows written. For example, a test-only app built with a smaller overhead, or a body just over 64 KiB + 100 bytes. |
| CR3 | low | `backend/src/supportops/jobs/worker.py:141`, `:347` | `run_once` calls `expire_leases()` over every tenant before `claim()`, with no per-tenant guard. An exception while expiring one tenant's job aborts the poll, so no tenant gets a claim on that pass. This is the same shared-loop pattern as M1's cleanup. | The only realistic triggers are transient database errors, which hit every tenant anyway, so the impact is small. But one persistently bad row would stop all ingestion until someone fixed it by hand. | Wrap each tenant's expiry loop in `try/except Exception: logger.exception(...)` and continue with the next tenant, as the cleanup fix did. |
| CR4 | low | `backend/tests/integration/test_ingestion_schema.py:37` | AC5 says the full-text match should be on a chunk produced "after indexing a document containing 'refunds'". The test queries the chunk the fixture inserted with raw SQL instead. | It still proves the generated `tsv` column and English stemming, so the risk is small. It doesn't prove that worker-written text (headings kept, `strip_headers=False`) is searchable. | Add the `plainto_tsquery('english','refund')` assertion to `test_markdown_reaches_indexed`, which already indexes a "Returns/Refunds" document through the worker. |

### Done well
- The fence is the first statement of every completion and failure transaction, and `LeaseLost` forces a rollback instead of relying on the caller to check a flag. `test_stale_worker_completion_is_fenced` uses salted fake embeddings, so it proves whose chunks survived, not just how many.
- `run_forever` clears the wake event before polling rather than after sleeping, so a wake during a job is not lost. `test_a_wake_during_a_job_is_not_lost` covers that subtle ordering.
- Every refused upload is checked to write no rows (`count_rows` before and after), including the forged `tenant_id`/`uploaded_by` form fields. That makes the "tenant comes from the session only" rule testable rather than a comment.
- Heavy dependencies stay lazy behind small seams (`Embedder` protocol, `embedder_factory`, `worker_factory`). This keeps `import supportops.main` light (AC22) and lets the whole worker run in milliseconds in tests.

## Recheck 2026-12-21
Verdict: APPROVED WITH SUGGESTIONS (no critical or high findings)

Scope: CR1, CR2 (this report) and QR2 (`review-quality.md`), against the fixes listed in `review.md` (commit 9ac748a). I read the changed files directly and did not run the tests. The CR2 mutation check is the author's claim and was not repeated here.

| ID | Status | Evidence |
|---|---|---|
| CR1 | Fixed | `ingestion/chunking.py:76-79`: once blank pieces are dropped, an empty `kept` raises `DocumentError(errors.NO_TEXT)` for both source types, before the chunk-cap check, so no embedding is spent. `unit/test_chunking.py:67-80` covers whitespace, a lone newline, and NUL plus spaces for `.md`, and asserts the exact message. The existing tests still hold: `:62` (a blank section beside a full one still gives chunks), `:91` (a PDF with blank pages) and `test_seed_data.py:176`. |
| CR2 | Fixed | `test_documents_api.py:229-246` sends a file of `SMALL_CAP + MULTIPART_OVERHEAD_BYTES` bytes. With the multipart framing added, the body is larger than the router limit set in `main.py:93`. The test expects a 413 whose body does not contain the route's `"File too large"` (`api/documents.py:78`), and checks that no rows were written. It imports the constant, so it keeps working if the overhead changes. |
| QR2 | Fixed | `jobs/worker.py:66`: `ClaimedJob.source_type` is now `SourceType \| None`. `:211` sets it to `None` when the document row is gone, so the invented `"md"` is gone. `:227-228` raises `CONTENT_MISSING` if either `content` or `source_type` is missing, and `:233` passes the narrowed type with no cast. The one remaining `cast` sits at the claim and is justified by the column's CHECK. Not raising inside `claim` is correct, because that would roll back the lease and the move to `processing`. |

New findings: none critical or high.
- (low, not blocking) `chunking.py:79` reuses R24's fixed `NO_TEXT` text, which mentions scanned PDFs, for Markdown too. `review.md` already records this. It is accurate enough, but an admin who uploads a blank `.md` will see a message about PDFs.
- (low) CR1's test is a unit test of `split_document`. No pipeline test drives a blank `.md` to `failed` through the worker. The worker's handling of `DocumentError` is already covered by `test_bad_pdfs_fail_on_the_first_attempt`, so the gap is small.
