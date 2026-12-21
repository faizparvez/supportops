Verdict: APPROVED WITH SUGGESTIONS
Reviewed-hash: a6fadf4ca7faf80f8640170921f627aa7e445a04
Date: 2026-12-21

The hash was updated after the fixes below and the code-reviewer recheck (2026-12-21: CR1, CR2, QR2 confirmed fixed, no new critical or high). The first review was at `a486c7b`.

## Must fix (critical and high)
None. All three reviewers report 0 critical and 0 high findings.

## Medium
- [x] CR1 fixed: `split_document` raises `DocumentError(NO_TEXT)` when no non-blank chunk is left, for any source type (R24). Before, a whitespace-only Markdown file ended `indexed` with 0 chunks. Test: `test_chunking.py::test_markdown_with_no_text_is_a_document_error[whitespace|newline|nul-and-space]`. The message is R24's fixed text, which mentions scanned PDFs even for Markdown.
- [x] CR2 fixed: `test_documents_api.py::test_a_body_past_the_router_limit_never_reaches_the_route` posts a body past `cap + MULTIPART_OVERHEAD_BYTES` and expects a 413 that is not the route's "File too large", with no rows written. Checked by mutation: with `max_body_size=` removed from `include_router`, the test fails with "the route read the body".
- [ ] SR1 deferred to M3: rate-limit `POST /auth/login`. Added to `docs/02-roadmap.md` M3 as a task and a required test (failures counted per hashed IP and per tenant/email, checked before `verify_password`, 429 with `Retry-After`).
- [ ] QR1 January: merging the requeue and fail branches in `expire_leases` and `record_failure` restructures the fenced job and document updates that AC12–AC14 cover. That's more than 15 lines and needs the lease tests rerun against Neon.
- [x] QR2 fixed: `ClaimedJob.source_type` is `SourceType | None`. It is `None` when the document row is gone, as `content` already was, and `prepare` raises `CONTENT_MISSING` for either, so the made-up `"md"` is gone. The one `cast` moved to `claim`, where the column's CHECK guarantees `'md'` or `'pdf'`. It did not become a raise in `claim`, because that would roll back the claim transaction.
- [ ] QR3 January: `JobStatus` and `DocumentStatus` enums touch about 25 call sites across the repositories, the worker and the model CHECKs. That's a refactor, not a small fix.
- [ ] QR4 January: resolved, non-optional worker settings mean a settings redesign (private raw fields plus properties, or a `WorkerSettings` dataclass), which counts as a design change.

## Low (all January)
- [ ] CR3: one tenant's `expire_leases` error stops the other tenants' expiry in that pass. A per-tenant guard is a worker behaviour change.
- [ ] CR4: AC5's full-text test queries a hand-inserted chunk rather than an indexed document.
- [ ] SR2: PDF parsing and embedding have no time or memory limit. They need a process-level limit, which fits the Oracle deploy.
- [ ] SR3: the multipart body is parsed before auth and CSRF. The router byte cap (now tested, CR2) already limits the cost.
- [ ] SR4: uploaded filenames keep control characters in `title` and `filename`.
- [ ] CR5 (recheck): a blank `.md` gets R24's message, which mentions scanned PDFs.
- [ ] CR6 (recheck): no worker-level test sends a blank `.md` through to `failed`.
- [ ] QR5–QR9: duplicated `WorkerFactory`, a defensive `getattr`, `EMBEDDING_DIMENSION` and sha256 repeated, a copied `DEFAULT_JOB_MAX_ATTEMPTS`, and a two-line docstring summary.
- [ ] Quality note: have `test_refused_uploads_write_nothing[missing-csrf]` also check the CSRF body, not just 403.

## CSRF test change (verified by mutation)
`test_csrf.py::test_every_unsafe_route_accepts_the_right_token` now compares `(status, body)` with `(403, {"detail": "CSRF check failed"})`, because the new upload route's role guard may also answer 403. `require_csrf` was mutated twice, and the file was restored from git after each run:
- Check removed: the 5 rejection tests in `test_csrf.py` and `test_documents_api.py::test_refused_uploads_write_nothing[missing-csrf]` fail.
- Check rejects every unsafe request: the changed test and `test_a_visitor_without_a_session_gets_a_working_token` fail.

## Tests run after the fixes
- `timeout 600 venv/Scripts/python -m pytest backend/tests/unit/test_chunking.py`: 12 passed.
- `timeout 600 venv/Scripts/python -m pytest <the new router-limit test> backend/tests/integration/test_worker_pipeline.py backend/tests/integration/test_m2_acceptance.py`: 18 passed in 192.86s.
- `ruff check`, `ruff format --check` and `mypy` pass.

## Reports
- [Code](review-code.md) · [Security](review-security.md) · [Quality](review-quality.md)
