---
name: project-m2-test-patterns
description: Spec 03 (M2 ingestion) test helpers, worker-test bait rule, and the gap file written by /test-feature
metadata:
  type: project
---

Spec 03 gap tests (2026-12-21, not executed by this agent): `backend/tests/integration/test_m2_acceptance.py` covers the end-to-end path upload -> worker drain -> GET /documents (AC13 API message, AC11 PDF messages via API, AC8/AC9 listing).

- `support/worker.py`: `make_worker(app_engine, embedder=..., worker_id=..., **settings)` (backoff 0 by default), `queue_document`, `expire_lease`, `move_run_after_back`, `job_row`, `document_row`, `chunk_rows`, `as_tenant`, `assert_no_claimable_jobs`.
- `support/embedders.py` `FakeEmbedder(error=..., salt=..., model_id=..., dimension=...)` counts `calls`; `support/pdfs.py` builds broken/encrypted/blank/two-page PDFs in code.
- Bait rule: `drain()` claims jobs in every tenant, so worker tests use `two_tenants` (not `two_tenants_with_job_bait`) and call `assert_no_claimable_jobs` first.
- Build-time tests assert error messages via `supportops.ingestion.errors` constants; acceptance tests use the spec's literal strings instead.

**Why:** these helpers make worker-level tests short; the bait rule prevents cross-test interference.
**How to apply:** reuse them for M3+ ingestion/retrieval tests. See [[project-m1-test-patterns]].
