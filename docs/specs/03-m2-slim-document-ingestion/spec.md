# Spec 03: Document ingestion (M2 slim)

- **Status:** Approved
- **Branch:** feat/03-m2-slim-document-ingestion
- **Roadmap milestone:** M2: Document ingestion pipeline (trimmed for the sprint)
- **Date:** 2026-12-21

## Overview

This feature lets a Veloura admin who has upload rights add a Markdown or PDF policy document and watch it move from `queued` to `indexed`. A background worker extracts the text, splits it into chunks, embeds each chunk with a local CPU model and stores the chunks with a vector and a full-text index. The demo admin can see the document list but can't upload. It also seeds Veloura's fictional policy documents (returns, shipping, sizing, FAQ, care) and one small project-management (PM) app document through the same pipeline. It's needed now because M3's cited answers search this indexed corpus, and the M3 golden set labels it. The scope is cut down for the sprint, by the author's decision: one spec, one branch, and the items in "Out of scope" move later.

### Differences from the existing docs

The author's request wins over the docs below. R40 covers the doc updates.

| Doc | Says | This spec |
|---|---|---|
| Roadmap, "Oracle migration (before M2)"; ADR-0023 decision (2026-12-17) | Oracle comes before M2, because M2 adds the worker and the embedding workload | Oracle moves **after** M2. No Render service was ever created (there is no deploy hook), so nothing is hosted until the Oracle feature; the worker runs only locally and in CI |
| Roadmap M2 | Upload PDF, Markdown **or a URL** (trafilatura) | PDF and Markdown only. URL ingestion is deferred |
| Roadmap M2, ADR-0006 | Lease **+ heartbeat**, and a 429 storm test | No heartbeat: the lease is set once at claim and must outlast a job (R20). No 429 handling, because no rate-limited API is called yet |
| Roadmap M2, ADR-0006, architecture Flow 1 | Injection-scan stub; `documents.progress`; quarantined chunks | No scan, no `progress` column, no `quarantined`/`guard_score` columns. M6 adds them with its own migration |
| Roadmap M2 | Move demo-user TTL cleanup to a periodic job | Cleanup stays the M1 lifespan task |
| ADR-0004 | "No storing of raw files" | Uploaded bytes are stored in Postgres (`bytea`, at most about 2 MB) only until the document reaches a final state (R4, R21, Q4) |
| Architecture §2 `jobs` | Has `heartbeat_at` | No `heartbeat_at` column (R6) |

## Depends on

- **M1 (done):** `tenants` and `users` with `can_upload`; forced RLS with the `NULLIF(current_setting('app.tenant_id', true), '')::uuid` policy (migration `0002`); `tenant_session()` in `db/session.py`; the `require_upload_admin` guard (`auth/dependencies.py`); app-wide CSRF (`require_csrf`); `GET /auth/me`; the seeder (`supportops.seed`) and its fixed tenant IDs; the lifespan pattern for background tasks (`main.py`, `demo/cleanup.py`); the RLS catalog test, the repository-coverage isolation test and the CI leak count; the SPA admin page.
- **M0b (done):** `scripts/download_models.sh` and the `.models/` cache, the `MODELS_DIR` and `ONNX_THREADS` settings, `scripts/check_wheels.sh`.
- **ADR-0004, ADR-0006, ADR-0009, ADR-0013.**
- **CI's Postgres:** the CI owner role is not a superuser (`scripts/ci_create_roles.sql`), and pgvector's control file isn't marked `trusted` ([vector.control](https://github.com/pgvector/pgvector/blob/master/vector.control)), so the owner can't run `CREATE EXTENSION vector`. CI must create the extension as `postgres` before migrating. On Neon the owner role can create it ([Neon: pgvector](https://neon.com/docs/extensions/pgvector)). The author checks that it exists on the `dev` and `test` branches.

## User stories

- As a Veloura admin with upload rights, I want to upload a Markdown or PDF policy, so that customers' questions can later be answered from it.
- As an admin, I want to see each document's status (`queued`, `processing`, `indexed`, `failed`) and a short reason when it failed, so that I know whether it's searchable.
- As a demo visitor signed in as the demo admin, I want to see the seeded policy documents and their status, so that I understand the knowledge base without being able to change it.
- As the author, I want a crashed or killed worker to never leave a document stuck or half-indexed, so that I can explain leases and fencing in an interview with tests to show.
- As the author, I want one fixed embedding model recorded on every chunk, so that search never compares vectors from two different models.

## Requirements

**Schema**

- **R1** A new migration shall create `documents`, `chunks` and `jobs`, and run `CREATE EXTENSION IF NOT EXISTS vector`. `downgrade` shall drop the three tables and leave the extension (the owner role may not own it).
- **R2** Each of the three tables shall have `tenant_id uuid NOT NULL`, RLS `ENABLE`d and `FORCE`d with M1's policy for reads and writes (`USING` and `WITH CHECK`), and lookup indexes that lead on `tenant_id`. The app role shall get `SELECT, INSERT, UPDATE, DELETE` on them and no `TRUNCATE`.
- **R3** Foreign keys shall keep links inside one tenant, as in M1: `UNIQUE (tenant_id, id)` on `documents`; `(tenant_id, document_id) -> documents(tenant_id, id) ON DELETE CASCADE` from `chunks` and `jobs`; `(tenant_id, uploaded_by) -> users(tenant_id, id)` from `documents`, with `uploaded_by` nullable for seeded documents.
- **R4** `documents` shall have: `id`, `tenant_id`, `title`, `filename`, `source_type` (`md` | `pdf`), `content bytea` (nullable), `content_sha256`, `size_bytes`, `status` (`queued` | `processing` | `indexed` | `failed`), `error` (nullable), `uploaded_by`, `created_at`, `updated_at`, `indexed_at`. Check constraints shall restrict `source_type` and `status`.
- **R5** `chunks` shall have: `id`, `tenant_id`, `document_id`, `ordinal`, `text`, `embedding vector(384) NOT NULL`, `embedding_model NOT NULL`, `tsv tsvector` derived from `text` with the `english` configuration (a stored generated column), `metadata jsonb` (heading path or page number), `created_at`. It shall have `UNIQUE (document_id, ordinal)`, an HNSW index on `embedding` with `vector_cosine_ops` ([pgvector: HNSW](https://github.com/pgvector/pgvector#hnsw)) and a GIN index on `tsv`.
- **R6** `jobs` shall have: `id`, `tenant_id`, `type` (only `ingest_document` for now), `document_id`, `status` (`queued` | `processing` | `done` | `failed`), `attempts`, `max_attempts`, `locked_by`, `lease_expires_at`, `run_after`, `last_error`, `created_at`, `updated_at`, and no `heartbeat_at`. A partial unique index shall allow at most one `queued` or `processing` job per document. Job `done` corresponds to document `indexed`; the other states have the same names.

**Upload API**

- **R7** `POST /documents` shall accept one file as `multipart/form-data`. It shall use M1's `require_upload_admin` guard: no session gives 401, a customer gives 403, and an admin without `can_upload` (the demo admin) gives 403. The app-wide CSRF check applies. A refused request shall write no rows.
- **R8** The file type shall be decided by extension **and** content. `.md` or `.markdown` must decode as UTF-8 (a BOM is allowed) and contain no NUL byte. `.pdf` must start with `%PDF-`. Anything else gives 415. An empty file gives 422. No rows are written in either case.
- **R9** The upload cap shall be a setting, `MAX_UPLOAD_BYTES` (default 2 MiB). A larger body gives 413, the server shall stop reading once the cap is passed, and no rows are written. FastAPI's `max_body_size` ([request body limits](https://fastapi.tiangolo.com/advanced/request-body-limits/)) may do this if the locked FastAPI version has it; otherwise the route reads at most cap + 1 bytes.
- **R10** An accepted upload shall, in one transaction, insert the `documents` row (`queued`, the bytes, their SHA-256, the size) and one `queued` job, then return 202 with `id`, `title` and `status`. The tenant and `uploaded_by` shall come from the `Principal` only. The title is the filename without any path, trimmed to 200 characters. Uploading the same file twice creates two documents.
- **R11** `GET /documents` shall return the caller's tenant's documents, newest first, to any admin of that tenant, the demo admin included: `id`, `title`, `source_type`, `size_bytes`, `status`, `error`, `chunk_count`, `created_at`, `updated_at`. It shall never return the bytes, the hash, chunk text or `jobs.last_error`. A customer gets 403; no session gives 401.
- **R12** `GET /auth/me` shall also return `can_upload`, read from the user's row, so the SPA knows whether to offer the upload form. The server guard (R7) stays the authority.

**Worker**

- **R13** One worker loop shall run in two modes, with the same code: (a) a documented separate command for local use, with a `--drain` option that processes every claimable job and then exits with code 0; (b) an asyncio task started in the FastAPI lifespan when the setting `WORKER_IN_PROCESS` is true (default false in development, true otherwise).
- **R14** The worker shall connect only with `APP_DATABASE_URL` (the app role, so RLS applies) and never with `DATABASE_URL`. Every transaction that touches `documents`, `chunks` or `jobs` shall first set `app.tenant_id` through `tenant_session()`. To find work, on each poll it shall read the tenant IDs from `tenants` and run one claim transaction per tenant, with the lease-expiry pass in the same loop, like M1's cleanup; no new role, policy or privileged function (Q1).
- **R15** The worker ID shall be unique per worker process (for example host, process ID and a random suffix), so two workers on one machine never share it.
- **R16** With no database configured, the lifespan shall not start the worker and no embedding model shall load. This keeps an image started without a database (for example a host before its database is wired) able to answer `/health` without loading the model; it is proven by unit and integration tests (see Constraints).
- **R17** In lifespan mode, the task shall not delay startup or `/health`, an exception in one iteration shall be logged and the loop shall go on, and shutdown shall cancel the task before the engine is disposed (as in M1's R34).
- **R18** **Claim.** In one transaction, the worker shall select the oldest `queued` job with `run_after <= now()` using `FOR UPDATE SKIP LOCKED LIMIT 1`, then set `status = 'processing'`, `locked_by = <worker id>`, `lease_expires_at = now() + LEASE`, `attempts = attempts + 1`, and set the document to `processing`.
- **R19** **Lease expiry.** On each poll, for every `processing` job whose `lease_expires_at` is in the past: if `attempts < max_attempts`, the job and its document go back to `queued`, `locked_by` is cleared and `run_after = now() + backoff(attempts)` (exponential, base a setting); otherwise both become `failed`, with the document error "Indexing did not finish after N attempts". Each job is handled in its own transaction.
- **R20** **No heartbeat.** The lease shall be a setting, `JOB_LEASE_SECONDS` (default 300), long enough for the largest allowed document. If a job outlives it, R21's fence makes the late worker harmless; R27's caps bound how long a job can take.
- **R21** **Fenced completion.** Writing the chunks (R30), setting the document to `indexed` (with `content` set to NULL, `indexed_at` set, `error` cleared) and setting the job to `done` shall happen in one transaction that begins with `UPDATE jobs ... WHERE id = :id AND locked_by = :me AND status = 'processing'`. If that updates zero rows, the whole transaction shall roll back and the worker discards its work. Recording a failure (R22) shall be fenced the same way.
- **R22** **Errors.** A document error (invalid PDF, encrypted PDF, no extractable text, over a cap in R27, a model mismatch in R29) shall fail the job and document at once, without retry, with a short fixed message in `documents.error`. Any other exception shall be retried through R19's backoff until `max_attempts` (setting, default 3), and then fail with the generic message "Indexing failed after N attempts". `jobs.last_error` shall hold the exception type and a message cut to 500 characters, and is never returned by the API. Recording a final failure shall also set `documents.content` to NULL, in the same fenced transaction (Q4).
- **R23** **Polling.** The worker shall claim again at once after finishing a job and sleep only when nothing is claimable. The sleep is the setting `WORKER_POLL_SECONDS` (default 5 in development, 600 otherwise, so a forgotten env var on a host can't keep Neon awake). In lifespan mode an accepted upload shall wake the worker straight away (an in-process signal, not a database query), so production can use a long interval (the `.env.example` comment recommends at least 600 seconds) and let Neon scale to zero.

**Pipeline**

- **R24** **Load.** Markdown is decoded as UTF-8. PDF text is extracted page by page with pypdf. An encrypted PDF, a PDF pypdf can't open, or a document with no text after extraction shall be a document error ("Could not read this PDF", "Encrypted PDFs aren't supported", "No extractable text: scanned PDFs aren't supported"). Every pypdf exception shall be caught, because pypdf doesn't promise which types it raises ([pypdf: security](https://pypdf.readthedocs.io/en/stable/user/security.html)).
- **R25** NUL characters shall be removed from extracted text, because a Postgres `text` value can't contain them ([PostgreSQL 17: character types](https://www.postgresql.org/docs/17/datatype-character.html)).
- **R26** **Split.** Markdown shall go through `MarkdownHeaderTextSplitter` (levels `#`, `##`, `###`) and then `RecursiveCharacterTextSplitter` on each section, keeping heading lines in the chunk text (`strip_headers=False`) and the heading path in `metadata` ([MarkdownHeaderTextSplitter](https://reference.langchain.com/python/langchain-text-splitters/markdown/MarkdownHeaderTextSplitter), [RecursiveCharacterTextSplitter](https://reference.langchain.com/python/langchain-text-splitters/character/RecursiveCharacterTextSplitter)). PDF text shall go through `RecursiveCharacterTextSplitter` one page at a time, keeping the 1-based page number in `metadata`. Chunk size and overlap are settings, sized so no chunk exceeds bge-small's 512-token limit (ADR-0009). Blank chunks are dropped. Ordinals run 0 to n-1 in document order.
- **R27** **Caps.** `MAX_PDF_PAGES` (default 200) and `MAX_CHUNKS_PER_DOCUMENT` (default 500) shall be settings. Passing either is a document error ("Document too large"), checked before embedding.
- **R28** **Embedder.** An `Embedder` interface shall expose `model_id`, `dimension` and `embed(texts) -> list of vectors`. The real implementation wraps fastembed `TextEmbedding` with `BAAI/bge-small-en-v1.5`, `threads = ONNX_THREADS` and `cache_dir = MODELS_DIR` ([fastembed](https://github.com/qdrant/fastembed)). It shall load lazily on the first job and be reused for the life of the worker. Embedding (and PDF parsing) shall run off the event loop in a worker thread, so the API keeps serving in lifespan mode.
- **R29** **One model per index.** The index model ID shall be one constant, `BAAI/bge-small-en-v1.5`, overridable only by tests. Before writing, the pipeline shall refuse the job (a document error, nothing written) if the embedder's `model_id` differs from it, if any vector's length isn't 384, or if the tenant already has chunks with a different `embedding_model`. Every chunk shall store `embedding_model`.
- **R30** **Write.** Deleting the document's existing chunks and inserting the new ones shall happen in R21's fenced transaction, so running the job again for the same document leaves exactly one set of chunks.
- **R31** Importing `supportops.main` shall not import fastembed, onnxruntime, pypdf, `langchain_text_splitters` or `langchain_core`. They're imported inside the functions that use them, as in M0b's spike.

**Seed documents**

- **R32** The repo shall contain fictional Markdown documents: five for Veloura (returns, shipping, sizing, FAQ, care guide) and one small one for the PM-app tenant. They shall agree with architecture §3.4: refunds only for delivered orders, within 30 days of delivery, and never for final-sale items. All names, addresses and contact details shall be fictional. The whole seed corpus shall come to at most 300 chunks.
- **R33** The seeder shall write each seed document with a fixed ID through the same rows as an upload (document with bytes and hash, plus a queued job). The seeder shall not load the embedding model or run the pipeline: the worker indexes the seed documents (`--drain` locally, the lifespan worker in production) (Q3).
- **R34** Running the seeder again shall create no duplicate documents, jobs or chunks. A seed document that is already `indexed` with the same SHA-256 shall be left alone (no new job, no re-embedding). A changed one shall be re-queued and its chunks replaced. One that has an active job shall be left alone. One that is `failed` with the same SHA-256 and no active job shall be re-queued, so rerunning the seeder is how a failed seed document is retried.

**SPA**

- **R35** The admin page shall show the tenant's documents with title, type, status, error and last update. While any document is `queued` or `processing`, it shall poll `GET /documents` (about every 3 seconds) and stop when none is.
- **R36** When `can_upload` is true, the admin page shall show an upload form (`.md`, `.markdown`, `.pdf`) that sends the CSRF header and refreshes the list after a 202. When it's false, the form is not shown and a note says uploads are disabled in the demo. 403, 413 and 415 responses shall show readable messages.
- **R37** The login page shall have a small "Admin sign-in" form (tenant slug, email, password) that calls the existing `POST /auth/login`; on success the SPA shows the admin pages, and on failure a generic error without saying which field was wrong (Q2).

**Settings, docs and tests**

- **R38** Every new setting shall be a typed field in `config.py` and documented in `.env.example` (M1 R39 rule; its test covers this).
- **R39** New dependencies shall be added with `uv add` after `bash scripts/check_wheels.sh` passes on all three platforms (see Constraints).
- **R40** The roadmap (M2 scope and deferred items; Oracle after M2 and why), architecture §1, §2 and Flow 1, a dated "Revised" line in ADR-0004 (bytes kept until indexed), ADR-0006 (heartbeat deferred) and ADR-0023 (a dated "Revised" note: no Render service was ever created; Oracle reordered after M2; the host decision is unchanged; the ADR's earlier text is not rewritten), the README and CLAUDE.md "Commands" (worker command, model download), CLAUDE.md "Current state" (no Render service exists and nothing is hosted until the Oracle feature), any README text that says Render is live (corrected to the same fact), and `docs/04-resume-map.md` shall match this spec when it lands.
- **R41** Tests for tenant isolation and for the lease rules shall be written, and seen to fail, before the code they cover.
- **R42** Unit and integration tests shall use a fake, deterministic embedder (384-dimension vectors with its own `model_id`) and never load a model. One integration test shall use the real bge-small model. It shall run in CI (model files cached between runs) and fail CI if it was skipped; locally it skips with a clear reason when the model files are missing.
- **R43** The CI leak count (M1 R43) shall include probes for the new repository functions and `GET /documents`. M1's repository-coverage test shall fail if a new repository function has no probe.

## Acceptance criteria

Integration tests run against Postgres as the app role unless stated otherwise.

- [ ] **AC1** (R1) As the owner role, upgrade to head, downgrade one step and upgrade again succeeds. After the upgrade, `documents`, `chunks` and `jobs` exist and `pg_extension` lists `vector`.
- [ ] **AC2** (R2) M1's catalog test lists `documents`, `chunks` and `jobs` with RLS enabled and forced. A privilege query shows the app role has no `TRUNCATE` on them.
- [ ] **AC3** (R2, R14) With tenant A set, raw SQL with no `WHERE` returns only tenant A rows from each of the three tables. Inserting a tenant B chunk is refused, and updating or deleting tenant B rows affects 0 rows.
- [ ] **AC4** (R3) As the owner, inserting a chunk or a job that points at another tenant's document fails with a foreign-key error. Deleting a document deletes its chunks and jobs.
- [ ] **AC5** (R5, R6) A catalog query finds the HNSW index with `vector_cosine_ops` on `chunks.embedding` and the GIN index on `chunks.tsv`. After indexing a document containing "refunds", `tsv @@ plainto_tsquery('english', 'refund')` finds that chunk. A second active job for the same document is refused by the partial unique index.
- [ ] **AC6** (R7, R10, R12) The upload admin's Markdown upload gives 202 with `status: queued`, and creates one document and one job whose `tenant_id` and `uploaded_by` come from the session, even when the form adds `tenant_id` or `uploaded_by` fields. The demo admin and a customer get 403, no session gets 401 and a missing CSRF header gets 403; none of them adds a row. `GET /auth/me` gives `can_upload` true for the upload admin and false for the demo admin.
- [ ] **AC7** (R8, R9) A `.txt` file, a `.pdf` not starting with `%PDF-` and a `.md` with invalid UTF-8 each give 415. An empty file gives 422. A file of `MAX_UPLOAD_BYTES + 1` gives 413. None adds a row.
- [ ] **AC8** (R11) The demo admin's `GET /documents` lists Veloura documents and never a PM-app one. No item has `content`, `content_sha256`, chunk text or `last_error`. A customer gets 403.
- [ ] **AC9** (R18, R21, R26, R30) With the fake embedder, a queued Markdown document reaches `indexed`: its job is `done`, `content` is NULL, ordinals are 0 to n-1, each chunk carries its heading path and the fake `model_id`.
- [ ] **AC10** (R24, R26) A two-page PDF fixture reaches `indexed` with chunks whose metadata pages are 1 and 2.
- [ ] **AC11** (R22, R24, R25, R27) A broken PDF, an encrypted PDF and a PDF with no text each reach `failed` on the first attempt (`attempts = 1`), with their fixed message and no chunks. A document over `MAX_CHUNKS_PER_DOCUMENT` fails with "Document too large" and the embedder is never called. Text containing a NUL character is indexed without error.
- [ ] **AC12** (R19) A `processing` job with an expired lease and `attempts < max_attempts` goes back to `queued` with `run_after` in the future, and its document to `queued`. Once `run_after` passes, another worker claims it and indexes it. This is the "killed worker" test.
- [ ] **AC13** (R19, R22) An expired job at `max_attempts` becomes `failed`, and so does its document. A fake embedder that always raises causes retries until `max_attempts`, then `failed` with "Indexing failed after N attempts". `GET /documents` shows that message and not the exception text.
- [ ] **AC14** (R21) Worker A claims a job, the lease expires, the job is re-queued and worker B claims it. A's completion updates zero rows and none of A's chunks remain. B's completion succeeds, and the chunks are B's only.
- [ ] **AC15** (R15, R18) Two workers draining 10 queued jobs at the same time process each job exactly once (`attempts = 1`) and all ten end `indexed`.
- [ ] **AC16** (R30) Re-queuing an indexed document with the same bytes and running it again leaves the same number of chunks, with no duplicate `(document_id, ordinal)`.
- [ ] **AC17** (R29) An embedder with a different `model_id`, an embedder returning 383-length vectors, and a tenant whose existing chunks have another `embedding_model` each make the job fail with no chunks written.
- [ ] **AC18** (R14) With queued jobs in both tenants, one drain indexes all of them and every chunk's `tenant_id` equals its document's. A worker built from settings with only `DATABASE_URL` set refuses to start.
- [ ] **AC19** (R13, R16, R17, R23) An app with `WORKER_IN_PROCESS=true` and a database indexes an upload without the separate command (fake embedder), before `WORKER_POLL_SECONDS` has passed. An iteration that raises is logged and a later job still indexes. Shutdown ends with no pending-task warning. An app with no database starts no worker, never constructs an embedder, and `/health` answers 200 within 5 seconds.
- [ ] **AC20** (R13) The documented worker command with `--drain` exits with code 0 once nothing is claimable, leaving no `queued` job with `run_after <= now()`.
- [ ] **AC21** (R23) With nothing to claim, the worker makes no claim query again until `WORKER_POLL_SECONDS` has passed. After a successful claim, the next claim starts without sleeping.
- [ ] **AC22** (R31) A subprocess that imports `supportops.main` finds none of the modules listed in R31 in `sys.modules`.
- [ ] **AC23** (R32, R33, R34) After seeding and draining, the five Veloura documents and the one PM-app document are `indexed`, with at most 300 chunks in total. Seeding again creates no job and leaves chunk IDs unchanged. With one seed document's content changed (test fixture), seeding again re-queues only that one, and draining replaces its chunks. A seed document set to `failed` (test fixture) with unchanged content is re-queued by seeding again.
- [ ] **AC24** (R26, R28, R29, R42) The real-model test indexes a seed document: every vector has length 384, every chunk's `embedding_model` is `BAAI/bge-small-en-v1.5`, and every chunk encodes to at most 512 tokens with the model's own tokenizer. The CI job summary shows it ran and wasn't skipped.
- [ ] **AC25** (R35, R36) Vitest tests: the list shows each status and the error text; polling stops when every document is `indexed` or `failed`; the form is hidden with the demo note when `can_upload` is false; an upload sends `X-CSRF-Token` and refreshes the list; 403, 413 and 415 show their messages.
- [ ] **AC26** (R43) The CI job summary shows a leak count of 0 and more probes than at the end of M1. Adding a repository function without a probe fails the coverage test.
- [ ] **AC27** (R38, R39, R40) Every new setting is in `.env.example` (existing test). `bash scripts/check_wheels.sh` prints OK for all three platforms. Manual `/validate` checklist: the docs in R40 are updated, and the roadmap shows Oracle after M2 with the reason.
- [ ] **AC28** (R41) `tasks.md` puts each isolation and lease-rule test task before the code it covers, and `bash scripts/check.sh` passes.

## Security, privacy and isolation

| Who | May | May not |
|---|---|---|
| Anonymous visitor | Nothing new | Upload or list documents (401) |
| Customer | Nothing new | Upload or list documents (403) |
| Demo admin (`can_upload = false`) | List Veloura's documents and their status | Upload (403, enforced by the guard reading the row each time) |
| Upload admin (`can_upload = true`) | Upload Markdown or PDF to their own tenant; list its documents | Choose the tenant or uploader, see another tenant's documents |
| Worker (app role) | Read and write the rows of the tenant it has set, one transaction at a time | Bypass RLS, or use the owner URL |

- **Isolation layers:** the tenant comes from the signed JWT for uploads and from the job row for the worker; repositories filter by `tenant_id`; RLS is forced on all three tables with a non-owner role; composite foreign keys stop cross-tenant links, which RLS can't, because foreign-key checks bypass it. Chunks carry `tenant_id` so M3's retriever runs under the same RLS.
- **Untrusted files:** uploads come only from trusted admins (visitors can't upload), but a file is still treated as hostile input: size cap before parsing, type checked by content, page and chunk caps, every parser exception caught, parsing off the event loop, never inside the request. Document text is never rendered as HTML in the SPA.
- **What isn't defended yet:** prompt injection hidden in documents. The injection scan arrives in M6, which must also scan chunks indexed before it. Until then the only uploaders are the author's admin and the seeder.
- **Error text:** `documents.error` holds fixed messages only. Exception details stay in `jobs.last_error` and the server log, and never reach the API.
- **Raw bytes:** kept only until the document reaches a final state (R21, Q4), reachable only under RLS, and never returned by any endpoint.
- **Personal data:** seed documents are fictional. Uploaded documents are tenant content, not customer PII (architecture §4.4).
- **Secrets:** none added.

## Out of scope

- URL and web-page ingestion (trafilatura).
- The injection-scan stub and Prompt Guard scanning, `progress` and quarantine columns (M6).
- Lease heartbeats, Prompt Guard rate-limit handling and the 429-storm test (back with the scan in M6).
- Moving the demo-user TTL cleanup to a periodic job; it stays the M1 lifespan task.
- Deleting, renaming or re-uploading over a document; per-admin upload rate limits.
- OCR for scanned PDFs, other formats (DOCX, HTML, TXT), languages other than English.
- Retrieval, reranking and chat (M3). This feature only builds the indexes M3 queries.
- LISTEN/NOTIFY between processes (ADR-0006 calls it optional).
- The Oracle deploy and running ingestion on any hosted database (after M2).

## Constraints

- **Hosting order (author decision):** Oracle moves after M2. No Render service was ever created (there is no deploy hook), so nothing is hosted until the Oracle feature. CI's container smoke run starts the image with an unmigrated database and `APP_ENV=development`, so the worker does not start there; it stays unchanged. R16 (no worker, no embedder without a database) is proven by AC19 and the no-database tests. The lifespan worker is therefore proven by tests, not on a host, until the Oracle feature.
- **Free tier:** Neon Free has 1 GB of storage and 100 CU-hours a month, and suspends after 5 minutes idle (ADR-0004). A worker polling every few seconds keeps the database awake, which is why R23 wakes the in-process worker on upload and allows a long poll interval. The local worker also keeps the `dev` branch awake while it runs, so it's started only when needed or with `--drain`. Bytes are cleared after indexing and the seed corpus is capped (R32) for the same storage reason.
- **CPU:** no GPU. bge-small on CPU with `ONNX_THREADS` (default 4 on the laptop) per ADR-0009. Embedding and parsing run in a thread, never on the event loop.
- **Windows:** async psycopg needs the Selector loop (existing `supportops.eventloop:selector_loop`), and the worker command must use it too. Commands and scripts are bash-compatible.
- **Direct endpoint only** (ADR-0004), for the worker as for the API.
- **pgvector extension:** see "Depends on". CI's role script must create `vector` as `postgres` before migrating.
- **Dependencies** (checked on PyPI 2026-12-21; all pure-Python `py3-none-any` wheels, so they install on `win_amd64`, `linux/amd64` and `linux/arm64`; `scripts/check_wheels.sh` must still pass after `uv add`):

| Package | Version checked | Wheel | Requires-Python | Required dependencies | Why |
|---|---|---|---|---|---|
| `pypdf` | 7.4.2 (2026-12-19) | `pypdf-7.4.2-py3-none-any.whl` | >=3.10 | none on 3.13 (`typing_extensions` only below 3.11); the `crypto` extra is **not** added, so AES-encrypted PDFs fail, which R24 does anyway | PDF text ([PyPI](https://pypi.org/project/pypdf/7.4.2/)) |
| `langchain-text-splitters` | 1.2.0 (2026-11-23) | `langchain_text_splitters-1.2.0-py3-none-any.whl` | >=3.11,<4 | `langchain-core>=1.4.7,<2`, already locked (the project requires `>=1.9.5`), so no new transitive packages | Splitters ([PyPI](https://pypi.org/project/langchain-text-splitters/1.2.0/)) |
| `python-multipart` | 0.0.37 (2026-12-18) | `python_multipart-0.0.37-py3-none-any.whl` | >=3.11 | none | FastAPI needs it for `UploadFile` ([FastAPI: request files](https://fastapi.tiangolo.com/tutorial/request-files/), [PyPI](https://pypi.org/project/python-multipart/0.0.37/)) |
| `pgvector` (only if the design uses its SQLAlchemy `Vector` type) | 0.5.1 (2026-10-09) | `pgvector-0.5.1-py3-none-any.whl` | >=3.10 | none declared | Vector column type ([PyPI](https://pypi.org/project/pgvector/0.5.1/)) |

- **Memory and imports:** heavy libraries stay out of `import supportops.main` (R31), as M0b required.
- **Existing behaviour:** `/health` always returns 200 within 5 seconds; M1's cleanup task, CSRF and guards are unchanged.
- **Style:** clear code the author can explain; every state change is one visible SQL update.

## Open questions

- **Q1** Decided: the worker loops over tenant IDs from `tenants` and claims per tenant under `tenant_session()` (no worker role, no SECURITY DEFINER function). Applied in R14.
- **Q2** Decided: add an "Admin sign-in" form (tenant slug, email, password) on the login page calling the existing `POST /auth/login`. Applied in R37.
- **Q3** Decided: the seeder writes documents and queued jobs only; the worker indexes them. Applied in R33.
- **Q4** Decided: bytes are cleared on a final failure too, in the same fenced transaction. Applied in R22.
