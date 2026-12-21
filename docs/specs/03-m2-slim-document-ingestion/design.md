# Design 03: Document ingestion (M2 slim)

- **Spec:** [spec.md](spec.md)
- **Status:** Draft
- **Date:** 2026-12-21

## Summary

One migration adds `documents`, `chunks` and `jobs` with M1's forced row-level security (RLS), composite tenant foreign keys and the pgvector extension. `POST /documents` checks the file, then writes a `queued` document with its bytes and a `queued` job in one transaction. A small `Worker` class, run as `python -m supportops.jobs` or as a lifespan task, claims jobs one tenant at a time with `FOR UPDATE SKIP LOCKED`. It splits and embeds the text in a thread and writes the chunks in one fenced transaction. Expired leases are re-queued or failed on each poll. This is the simplest design that meets the spec because it reuses M1's pieces unchanged (`tenant_session()`, the per-tenant loop from `demo/cleanup.py`, the guards, the repository pattern and its isolation probes). Each state change is one visible SQL `UPDATE`, and it adds no new service, role or privileged function.

## Components and files

Backend paths are relative to `backend/src/supportops/` unless they start with another folder.

| Component | Responsibility | Files (new or changed) | Requirements |
| --- | --- | --- | --- |
| Settings | New typed fields and their validators | `config.py` (changed), `.env.example` (changed) | R9, R13, R19, R20, R22, R23, R26, R27, R38 |
| Vector column type | A 20-line SQLAlchemy `UserDefinedType` for `vector(384)`, so no `pgvector` Python package is needed | `db/types.py` (new) | R5 |
| Models | `Document`, `Chunk`, `Job` | `db/models.py` (changed) | R4, R5, R6 |
| Migration 0003 | Extension, three tables, constraints, indexes, RLS, grants, downgrade | `backend/migrations/versions/20261221_0003_documents_chunks_jobs.py` (new) | R1-R6 |
| Repositories | Every read and write of the three tables, each taking `(session, tenant_id, ...)` | `db/repositories/documents.py`, `chunks.py`, `jobs.py` (new) | R10, R11, R14, R18, R19, R21, R22, R29, R30, R43 |
| File type check | Decide `md` or `pdf` from the extension and the content | `ingestion/filetypes.py` (new) | R8 |
| Document errors | `DocumentError` and its fixed messages | `ingestion/errors.py` (new) | R22, R24, R27, R29 |
| Loaders | Markdown decode; PDF pages with pypdf; NUL removal | `ingestion/loaders.py` (new) | R24, R25, R27 |
| Chunking | Header split, then recursive split; heading path or page in metadata; chunk cap | `ingestion/chunking.py` (new) | R26, R27 |
| Embedder | `Embedder` protocol, `FastembedEmbedder`, `INDEX_MODEL_ID`, `EMBEDDING_DIMENSION` | `retrieval/embedder.py`, `retrieval/__init__.py` (new) | R28, R29, R31 |
| Worker | Claim, lease expiry, prepare, fenced complete or fail, poll loop, wake signal, worker ID | `jobs/__init__.py`, `jobs/worker.py` (new) | R13-R23, R28-R30 |
| Worker command | `python -m supportops.jobs [--drain]` | `jobs/__main__.py` (new) | R13, R14 |
| Documents API | `POST /documents`, `GET /documents` | `api/documents.py` (new) | R7-R11 |
| Who am I | `can_upload` in `UserInfo` | `api/auth.py` (changed) | R12 |
| App factory | Mount the documents router with a body limit; start and stop the worker task | `main.py` (changed) | R9, R13, R16, R17, R23 |
| Seed corpus | Five Veloura documents, one Planloom document | `seed/documents/veloura/{returns-and-refunds,shipping,sizing-guide,faq,care-guide}.md`, `seed/documents/planloom/getting-started.md` (new) | R32 |
| Seeder | Write seed documents and queued jobs, idempotently | `seed/data.py`, `seed/seeder.py`, `seed/__main__.py` (changed) | R33, R34 |
| SPA API client | `apiPost` with an optional JSON or `FormData` body; documents calls; `can_upload`; admin login | `frontend/src/api/client.ts`, `api/auth.ts` (changed); `frontend/src/api/documents.ts` (new) | R35-R37 |
| SPA admin page | Document list with polling; upload form or demo note | `frontend/src/pages/AdminPage.tsx` (changed); `frontend/src/components/DocumentList.tsx`, `components/UploadForm.tsx` (new) | R35, R36 |
| SPA login page | "Admin sign-in" form | `frontend/src/pages/LoginPage.tsx` (changed) | R37 |
| SPA messages | Readable upload and login errors | `frontend/src/lib/errors.ts` (changed) | R36, R37 |
| CI | Create `vector` as `postgres`; cache and download models; require the real-model test | `scripts/ci_create_roles.sql`, `.github/workflows/ci.yml` (changed) | R1, R42 |
| Dependencies | `pypdf`, `langchain-text-splitters`, `python-multipart` (added with `uv add`) | `pyproject.toml`, `uv.lock` (changed); `pyproject.toml` pytest marker `real_model` | R39 |
| Docs | Roadmap, architecture, ADR revisions, README, CLAUDE.md, resume map | `docs/02-roadmap.md`, `docs/01-architecture.md`, `docs/adr/0004-…`, `0006-…`, `0023-…`, `docs/adr/README.md`, `README.md`, `CLAUDE.md`, `docs/04-resume-map.md` (changed) | R40 |
| Test support | Three tables in the two-tenant fixture, fake embedder, PDF builders | `backend/tests/support/tenants.py` (changed); `backend/tests/support/embedders.py`, `support/pdfs.py`, `support/worker.py` (new) | R41-R43 |

**Existing tests that must change**

| Test | Why |
|---|---|
| `support/tenants.py` | `TRUNCATE tenants, users, …` fails once `documents` references `tenants` and `users`: add the three tables to both `TRUNCATE`s, to `TENANT_TABLES`, to `SeededTenant.ids()` and to the fixture inserts |
| `integration/test_rls_raw_sql.py` | `insert_for_b()` needs a branch for each new table (it is parametrized over `TENANT_TABLES`) |
| `integration/test_repository_isolation.py` | New probes in `PROBES` (the coverage test fails until they exist) |
| `integration/test_foreign_keys.py` | New cross-tenant cases for `chunks` and `jobs` (AC4) |
| `integration/test_migrations.py` | Also checks that the three tables and `vector` exist after the upgrade (AC1) |
| `integration/test_seeder.py` | `count_rows()` now also counts documents and jobs; reseeding must not change them |
| `unit/test_spike.py` | `HEAVY_MODULES` gains the R31 modules (AC22) |
| `unit/test_config.py` | New defaults, minimums and the `.env.example` check for new fields |
| `integration/test_auth_api.py`, `test_demo_login.py` | `UserInfo` gains `can_upload` |
| `frontend/src/pages/AdminPage.test.tsx`, `LoginPage.test.tsx`, `api/client.test.ts` | New list, form and body behaviour |

## Interfaces

### Settings (`config.py`)

| Env name | Field and type | Default | Notes |
|---|---|---|---|
| `MAX_UPLOAD_BYTES` | `max_upload_bytes: int`, `ge=1` | 2 097 152 (2 MiB) | R9 |
| `WORKER_IN_PROCESS` | `worker_in_process: bool \| None` | `None`, resolved by a validator to `False` when `APP_ENV=development`, else `True` | The same pattern as `cors_origins` (R13) |
| `WORKER_POLL_SECONDS` | `worker_poll_seconds: int \| None`, `ge=1` | `None`, resolved by a validator to `5` when `APP_ENV=development`, else `600` | Same pattern as `WORKER_IN_PROCESS`: a forgotten env var on the Oracle host can't make the worker poll Neon every 5 s and keep it awake all day (R23) |
| `JOB_LEASE_SECONDS` | `job_lease_seconds: int`, `ge=30` | 300 | R20 |
| `JOB_MAX_ATTEMPTS` | `job_max_attempts: int`, `ge=1` | 3 | Copied into each new `jobs` row (R22) |
| `JOB_BACKOFF_BASE_SECONDS` | `job_backoff_base_seconds: int`, `ge=0` | 30 | `backoff(n) = base * 2**(n-1)`. Tests use 0 so retries run at once (R19) |
| `MAX_PDF_PAGES` | `max_pdf_pages: int`, `ge=1` | 200 | R27 |
| `MAX_CHUNKS_PER_DOCUMENT` | `max_chunks_per_document: int`, `ge=1` | 500 | R27 |
| `CHUNK_SIZE_CHARS` | `chunk_size_chars: int`, `ge=200, le=1500` | 1000 | Characters. At three or more characters per token, 1500 stays under bge-small's 512 tokens; AC24 checks with the real tokenizer (R26) |
| `CHUNK_OVERLAP_CHARS` | `chunk_overlap_chars: int`, `ge=0` | 150 | A validator requires overlap < size |

### Vector type (`db/types.py`)

```python
class Vector(UserDefinedType[list[float]]):
    cache_ok = True
    def __init__(self, dimension: int) -> None
    def get_col_spec(self, **kw: Any) -> str            # "vector(384)"
    def bind_processor(self, dialect) -> Callable        # [0.1, 0.2] -> "[0.1,0.2]"
    def bind_expression(self, bindvalue) -> ColumnElement # CAST(:param AS vector): the text is cast explicitly, so the insert never depends on an implicit cast
    def result_processor(self, dialect, coltype) -> Callable  # "[0.1,0.2]" -> [0.1, 0.2]
```

### Embedder (`retrieval/embedder.py`)

```python
INDEX_MODEL_ID = "BAAI/bge-small-en-v1.5"   # the one model of the index (R29); a unit test checks it equals spike/steps.EMBED_MODEL
EMBEDDING_DIMENSION = 384

class Embedder(Protocol):
    model_id: str
    dimension: int
    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...

class FastembedEmbedder:
    """Loads TextEmbedding(INDEX_MODEL_ID, cache_dir=str(models_dir), threads=threads) in __init__.
    fastembed is imported inside __init__, never at module level (R31)."""
    def __init__(self, models_dir: Path, threads: int) -> None
    def embed(self, texts: Sequence[str]) -> list[list[float]]   # numpy arrays -> lists

EmbedderFactory = Callable[[], Embedder]
```

### Ingestion (`ingestion/`)

```python
# filetypes.py
SourceType = Literal["md", "pdf"]
class UnsupportedFileType(Exception): ...
def detect_source_type(filename: str, data: bytes) -> SourceType
    # .md/.markdown: data.decode("utf-8-sig") succeeds and b"\x00" not in data -> "md"
    # .pdf: data.startswith(b"%PDF-") -> "pdf"; anything else raises UnsupportedFileType

# errors.py
class DocumentError(Exception):   # a problem with the document itself: never retried (R22)
    message: str                  # one of the constants below, shown to the admin
COULD_NOT_READ_PDF = "Could not read this PDF"
ENCRYPTED_PDF = "Encrypted PDFs aren't supported"
NO_TEXT = "No extractable text: scanned PDFs aren't supported"
TOO_LARGE = "Document too large"
MODEL_MISMATCH = "Embedding model mismatch"
CONTENT_MISSING = "Could not read this document"   # bytes already cleared; only reachable by a bug or manual SQL

# loaders.py  (pypdf imported inside load_pdf_pages)
def load_markdown(data: bytes) -> str                         # utf-8-sig, NULs removed
def load_pdf_pages(data: bytes, max_pages: int) -> list[str]  # one string per page, NULs removed

# chunking.py  (langchain_text_splitters imported inside the functions)
@dataclass(frozen=True)
class ChunkDraft:
    ordinal: int
    text: str
    metadata: dict[str, Any]     # {"headings": ["Returns", "Window"]} or {"page": 2}
@dataclass(frozen=True)
class SplitSettings:
    chunk_size: int; chunk_overlap: int; max_pdf_pages: int; max_chunks: int
def split_document(source_type: SourceType, data: bytes, limits: SplitSettings) -> list[ChunkDraft]
    # load, split, drop blank chunks, number 0..n-1, raise DocumentError(TOO_LARGE) past max_chunks
```

### Repositories (`db/repositories/`)

Every function takes `session` and `tenant_id` first and filters by `tenant_id` (M1's signature test checks this). All times come from the database's `now()`, so two workers agree on them.

```python
# documents.py
async def create_document(session, tenant_id, *, title: str, filename: str, source_type: str,
                          content: bytes, uploaded_by: UUID | None, document_id: UUID | None = None) -> Document
    # status "queued", content_sha256 = sha256(content).hexdigest(), size_bytes = len(content)
async def get_document(session, tenant_id, document_id) -> Document | None
async def list_documents(session, tenant_id) -> list[DocumentSummary]
    # newest first; chunk_count by a correlated count(*); never selects content, hash or text
async def requeue_document(session, tenant_id, document_id, *, content: bytes) -> None
    # the seeder's re-queue: new bytes, hash and size; status "queued"; error NULL
async def set_document_status(session, tenant_id, document_id, status: str, *,
                              error: str | None = None, clear_content: bool = False) -> None
    # also sets updated_at = now(), and indexed_at = now() when status is "indexed"

# jobs.py
async def enqueue_job(session, tenant_id, document_id, *, max_attempts: int) -> Job
async def has_active_job(session, tenant_id, document_id) -> bool
async def claim_next_job(session, tenant_id, *, worker_id: str, lease_seconds: int) -> Job | None
    # R18: SELECT ... WHERE status='queued' AND run_after <= now() ORDER BY created_at
    #      FOR UPDATE SKIP LOCKED LIMIT 1, then one UPDATE
async def find_expired_job(session, tenant_id) -> Job | None
    # status='processing' AND lease_expires_at < now(), FOR UPDATE SKIP LOCKED LIMIT 1
async def expire_job(session, tenant_id, job_id, *, requeue_after_seconds: int | None,
                     last_error: str) -> bool
    # WHERE id AND status='processing' AND lease_expires_at < now();
    # requeue_after_seconds None -> 'failed', else 'queued' with run_after = now() + delay
async def fence_job(session, tenant_id, job_id, *, worker_id: str, status: str,
                    last_error: str | None = None, requeue_after_seconds: int | None = None) -> bool
    # R21: UPDATE jobs SET status=:status, ... WHERE id=:id AND locked_by=:me AND status='processing'
    # returns rowcount == 1

# chunks.py
@dataclass(frozen=True)
class NewChunk:
    ordinal: int; text: str; embedding: list[float]; embedding_model: str; metadata: dict[str, Any]
async def replace_chunks(session, tenant_id, document_id, chunks: Sequence[NewChunk]) -> int
    # DELETE the document's chunks, then INSERT the new ones (R30)
async def other_model_exists(session, tenant_id, model_id: str) -> bool
    # any chunk of the tenant with embedding_model <> model_id (R29)
```

### Worker (`jobs/worker.py`)

```python
def new_worker_id() -> str    # f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(4)}" (R15)

@dataclass(frozen=True)
class ClaimedJob:
    job_id: UUID; tenant_id: UUID; document_id: UUID; attempts: int; max_attempts: int
    source_type: str; content: bytes | None

class Worker:
    def __init__(self, engine: AsyncEngine, settings: Settings, *,
                 embedder_factory: EmbedderFactory | None = None,   # default: FastembedEmbedder(settings.models_dir, settings.onnx_threads)
                 index_model_id: str = INDEX_MODEL_ID,               # tests only (R29)
                 worker_id: str | None = None) -> None
    worker_id: str
    def wake(self) -> None                     # asyncio.Event.set(): an upload wakes the loop (R23)
    async def run_forever(self) -> None        # lifespan and plain command mode
    async def drain(self) -> int               # --drain: run_once until False; returns jobs processed
    async def run_once(self) -> bool           # expire_leases(), then claim and process one job; True if one was claimed
    async def expire_leases(self) -> int       # R19, one transaction per expired job, every tenant
    async def claim(self) -> ClaimedJob | None # R18, one transaction per tenant until one succeeds
    async def prepare(self, job: ClaimedJob) -> list[NewChunk]   # split + embed in threads; raises DocumentError
    async def complete(self, job: ClaimedJob, chunks: list[NewChunk]) -> bool   # R21 fenced; False = lease lost
    async def record_failure(self, job: ClaimedJob, error: Exception) -> bool   # R22 fenced
```

`claim`, `prepare`, `complete` and `record_failure` are public so the lease tests (AC14) can run two workers step by step.

### Worker command (`jobs/__main__.py`)

```bash
venv/Scripts/python -m supportops.jobs            # poll until Ctrl+C
venv/Scripts/python -m supportops.jobs --drain    # process every claimable job, then exit 0
```

`main(argv: list[str] | None = None, settings: Settings | None = None, *, worker_factory: Callable[[AsyncEngine], Worker] | None = None) -> int`. It returns 1, with "The worker needs APP_DATABASE_URL (the app role); it never uses DATABASE_URL." on stderr, when `app_database_url` is unset, and opens no connection. It runs on `asyncio.run(..., loop_factory=selector_loop)` and configures `logging.basicConfig(level=INFO)`.

### App factory (`main.py`)

`create_app(settings: Settings | None = None, *, worker_factory: Callable[[AsyncEngine], Worker] | None = None)`. The default factory builds `Worker(engine, settings)`. Tests pass one with a fake embedder. `app.state.worker: Worker | None` is set in the lifespan. The documents router is included with `max_body_size=settings.max_upload_bytes + MULTIPART_OVERHEAD_BYTES` (64 KiB). The locked FastAPI 0.165.0 has `max_body_size` on `include_router` (checked in `venv/Lib/site-packages/fastapi/routing.py`; [FastAPI: request body limits](https://fastapi.tiangolo.com/advanced/request-body-limits/)), and it answers 413 and stops reading once the limit is passed.

### HTTP routes

| Method and path | Guard | Request | Responses |
|---|---|---|---|
| `POST /documents` | `require_upload_admin`, app-wide CSRF | `multipart/form-data`, field `file` (other fields ignored) | **202** `{"id": uuid, "title": str, "status": "queued"}`; 401 no session; 403 customer, demo admin or CSRF; 413 body or file over the cap; 415 type; 422 empty file or no `file` field; 503 no database |
| `GET /documents` | `require_role(ADMIN)` | none | **200** `[{"id", "title", "source_type", "size_bytes", "status", "error", "chunk_count", "created_at", "updated_at"}]`, newest first; 401; 403 customer |
| `GET /auth/me` (changed) | `get_principal` | none | `UserInfo` gains `can_upload: bool` from the user's row. Login and demo responses gain it too, since they return the same model |

The route checks in order: read at most `max_upload_bytes + 1` bytes of the file (more gives 413), empty (422), then `detect_source_type` (415). Title and filename: `PurePosixPath(name.replace("\\", "/")).name.strip()`, the title cut to 200 characters and the filename to 255. After the transaction commits, the route calls `app.state.worker.wake()` if a worker is running.

### SPA (`frontend/src/`)

```ts
// api/client.ts
export async function apiPost<T>(path: string, body?: { json?: unknown; form?: FormData }): Promise<T>
// api/auth.ts
interface UserInfo { ...; can_upload: boolean }
export const adminLogin = (c: { tenant: string; email: string; password: string }) =>
  apiPost<UserInfo>('/auth/login', { json: c })
// api/documents.ts
export type DocumentStatus = 'queued' | 'processing' | 'indexed' | 'failed'
export interface DocumentSummary { id; title; source_type: 'md' | 'pdf'; size_bytes; status; error: string | null;
                                   chunk_count; created_at; updated_at }
export const fetchDocuments = () => apiGet<DocumentSummary[]>('/documents')
export const uploadDocument = (file: File) => { const f = new FormData(); f.append('file', file);
                                               return apiPost<{ id: string; title: string; status: DocumentStatus }>('/documents', { form: f }) }
// lib/errors.ts
export function uploadErrorMessage(error: unknown): string   // 403, 413, 415, 422 -> fixed sentences
export function adminLoginErrorMessage(error: unknown): string   // 401 -> "Sign-in failed. Check your details and try again."
```

`DocumentList` uses `useQuery({ queryKey: ['documents'], queryFn: fetchDocuments, refetchInterval: (q) => hasActive(q.state.data) ? 3000 : false })`. `UploadForm` (`accept=".md,.markdown,.pdf"`) is shown only when `user.can_upload`. Otherwise a note says "Uploads are disabled in the demo." Document text is never rendered, and titles and errors are rendered as plain text.

## Data changes

Migration `0003` (revises `0002`). Constraint names follow M1's naming convention.

`upgrade()`:

1. `CREATE EXTENSION IF NOT EXISTS vector`. In CI it already exists (created by `postgres`), so this is a no-op for the owner.
2. **`documents`**: `id uuid PK`, `tenant_id uuid NOT NULL` FK `tenants(id)`, `title text NOT NULL`, `filename text NOT NULL`, `source_type text NOT NULL`, `content bytea NULL`, `content_sha256 text NOT NULL`, `size_bytes integer NOT NULL`, `status text NOT NULL DEFAULT 'queued'`, `error text NULL`, `uploaded_by uuid NULL`, `created_at`, `updated_at` (`timestamptz NOT NULL DEFAULT now()`), `indexed_at timestamptz NULL`.
   - `UNIQUE (tenant_id, id)`; FK `(tenant_id, uploaded_by) -> users(tenant_id, id)` (no `ON DELETE`: admins are never deleted, and the default `MATCH SIMPLE` skips the check when `uploaded_by` is NULL).
   - Checks: `source_type IN ('md','pdf')`, `status IN ('queued','processing','indexed','failed')`, `size_bytes > 0`.
   - Index `ix_documents_tenant_created (tenant_id, created_at DESC)`.
3. **`chunks`**: `id uuid PK`, `tenant_id`, `document_id`, `ordinal integer NOT NULL`, `text text NOT NULL`, `embedding vector(384) NOT NULL`, `embedding_model text NOT NULL`, `tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED` (`sa.Computed(..., persisted=True)`), `metadata jsonb NOT NULL DEFAULT '{}'`, `created_at`.
   - FK `(tenant_id, document_id) -> documents(tenant_id, id) ON DELETE CASCADE`; `UNIQUE (document_id, ordinal)`; check `ordinal >= 0`.
   - Indexes: `ix_chunks_tenant_document (tenant_id, document_id)`; `ix_chunks_embedding_hnsw USING hnsw (embedding vector_cosine_ops)` ([pgvector: HNSW](https://github.com/pgvector/pgvector#hnsw)); `ix_chunks_tsv USING gin (tsv)`.
4. **`jobs`**: `id uuid PK`, `tenant_id`, `type text NOT NULL DEFAULT 'ingest_document'`, `document_id uuid NOT NULL`, `status text NOT NULL DEFAULT 'queued'`, `attempts integer NOT NULL DEFAULT 0`, `max_attempts integer NOT NULL DEFAULT 3`, `locked_by text NULL`, `lease_expires_at timestamptz NULL`, `run_after timestamptz NOT NULL DEFAULT now()`, `last_error text NULL`, `created_at`, `updated_at`.
   - FK `(tenant_id, document_id) -> documents(tenant_id, id) ON DELETE CASCADE`.
   - Checks: `type IN ('ingest_document')`, `status IN ('queued','processing','done','failed')`, `attempts >= 0`, `max_attempts >= 1`.
   - Indexes: `ix_jobs_claim (tenant_id, status, run_after, created_at)`; `ix_jobs_tenant_document (tenant_id, document_id)`; partial unique `uq_jobs_one_active (tenant_id, document_id) WHERE status IN ('queued','processing')`.
5. For each of the three tables: `ENABLE` and `FORCE ROW LEVEL SECURITY`, and policy `tenant_isolation` with `USING` and `WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)`, the same constant as `0002`.
6. `GRANT SELECT, INSERT, UPDATE, DELETE ON documents, chunks, jobs TO supportops_app`. No `TRUNCATE`.

`updated_at` is set by each `UPDATE` statement (`updated_at = now()`), not by a trigger, so every change is visible in one place.

`downgrade()`: drop `jobs`, `chunks`, `documents` (policies, indexes and grants go with them). The `vector` extension stays (R1).

**Rollback:** `alembic downgrade 0002` removes the three tables and all ingested data. Seed documents come back with `supportops.seed` plus a drain.

**Seed data:** `SampleTenant` gains `documents: tuple[SeedDocument, ...]`, where `SeedDocument(key, filename, title)` reads its bytes with `importlib.resources` from `seed/documents/<slug>/<filename>`. The fixed ID is `uuid5(NAMESPACE, f"{slug}/documents/{key}")`.

## Flow

```mermaid
sequenceDiagram
    participant A as Upload admin (SPA)
    participant API as FastAPI
    participant W as Worker (lifespan task or command)
    participant T as Thread (to_thread)
    participant DB as Postgres (app role, RLS)
    A->>API: POST /documents (file, X-CSRF-Token)
    API->>API: body limit, guard, size, empty, type
    API->>DB: tx(tenant): INSERT documents(queued, bytes) + jobs(queued)
    API-->>A: 202 {id, title, queued}
    API->>W: wake()
    W->>DB: tx: SELECT id FROM tenants
    loop each tenant
        W->>DB: tx(tenant): expire leases (one tx per job)
    end
    W->>DB: tx(tenant): claim (FOR UPDATE SKIP LOCKED) + document processing + read bytes
    W->>T: split_document (pypdf, splitters)
    W->>T: embedder.embed(texts) (model loaded on first job)
    W->>DB: tx(tenant): fence UPDATE jobs → done; model check; replace chunks; document indexed, bytes NULL
    A->>API: GET /documents (every 3 s while queued/processing)
    API-->>A: list with status and chunk_count
```

Steps:

1. **Upload.** FastAPI enforces the router body limit while it reads the multipart body (413). Then the CSRF dependency (403) and `require_upload_admin` (401 or 403) run. The route reads the file, checks size (413), empty (422) and type (415), and inserts both rows in one `tenant_session(principal.tenant_id)` transaction. It replies 202, then calls `wake()`. No row is written on any refusal because every check happens before the transaction.
2. **Poll.** Each pass of `run_forever` first clears the wake event, then calls `run_once()`. If no job was claimed, it waits on the wake event with a timeout of `worker_poll_seconds`. If a job was claimed, it loops at once (R23). Clearing before the poll rather than after the wait means a `wake()` that arrives while `run_once()` is running is kept, and the next wait returns at once instead of sleeping the full interval. An exception from `run_once` is logged with `logger.exception` and treated as "nothing claimed", so the loop goes on (R17).
3. **Lease expiry** (`expire_leases`). For each tenant, the worker repeats `find_expired_job` + `expire_job` + `set_document_status`, each in its own `tenant_session`, until none is left. If `attempts < max_attempts`, the job and document go to `queued`, with `run_after = now() + backoff(attempts)` and `locked_by` cleared. Otherwise both go to `failed`, the document error is `Indexing did not finish after N attempts` and `content` is set to NULL.
4. **Claim** (`claim`). For each tenant in slug order, one `tenant_session` runs `claim_next_job`, `set_document_status(processing)` and `get_document` (for the bytes and the type). It stops at the first tenant with a job.
5. **Prepare** (`prepare`, outside any transaction). If `content` is NULL, raise `DocumentError(CONTENT_MISSING)`. If the embedder's `model_id` differs from `index_model_id`, raise `MODEL_MISMATCH` before any CPU work. `asyncio.to_thread(split_document, ...)` applies the page cap before extracting text and the chunk cap before embedding. The embedder is built on the first job with `asyncio.to_thread(factory)` and kept for the life of the worker. `asyncio.to_thread(embedder.embed, texts)` follows. Any vector whose length is not `EMBEDDING_DIMENSION` raises `MODEL_MISMATCH`.
6. **Complete** (`complete`). One `tenant_session`: `fence_job(status="done")`. If that returns False, the worker raises an internal `LeaseLost`, so the transaction rolls back, and it logs "lease lost, work discarded". Otherwise it runs `other_model_exists(index_model_id)` (True raises `DocumentError(MODEL_MISMATCH)`, which rolls everything back), then `replace_chunks`, then `set_document_status(indexed, clear_content=True)`.
7. **Failure** (`record_failure`). One `tenant_session`.
   - `DocumentError`: `fence_job(failed, last_error=message)`, and the document goes to `failed` with the message and `content` set to NULL.
   - Any other exception with `attempts < max_attempts`: `fence_job(queued, requeue_after_seconds=backoff(attempts), last_error=…)`, and the document goes back to `queued`.
   - Otherwise: `fence_job(failed)`, and the document goes to `failed` with `Indexing failed after N attempts` and `content` set to NULL.
   - If the fence updates zero rows, nothing is written.
8. **Seeder.** In each tenant's transaction, after the users, it processes each `SeedDocument`:
   - no row: `create_document` + `enqueue_job`
   - an active job: leave the document alone
   - `indexed` and the same SHA-256: leave it alone
   - otherwise: `requeue_document` + `enqueue_job`

   The seeder runs as the owner (`DATABASE_URL`) and never loads the model. The worker indexes the documents.
9. **Lifespan.** If `database.engine` is set and `settings.worker_in_process` is true, the lifespan calls `worker_factory(engine)`, stores the worker in `app.state.worker` and runs `asyncio.create_task(worker.run_forever(), name="ingestion-worker")`. On shutdown it cancels the worker and the cleanup task and awaits both (suppressing `CancelledError`) before `engine.dispose()`. With no engine, the factory is never called (R16).

## Error handling

| Failure | What the user sees | What is logged / stored |
|---|---|---|
| No session / customer / demo admin / bad CSRF on upload | 401 / 403 / 403 / 403; SPA: "You don't have permission to upload documents." | Nothing new |
| Body over the router limit, or file over `MAX_UPLOAD_BYTES` | 413; SPA: "This file is too large." | Nothing |
| Wrong extension, PDF without `%PDF-`, Markdown not UTF-8 or with NUL | 415; SPA: "Only Markdown (.md, .markdown) and PDF files are supported." | Nothing |
| Empty file | 422; SPA: "This file is empty." | Nothing |
| No database configured | 503 | Existing `/health` reporting |
| Admin sign-in with wrong tenant, email or password | 401; SPA: "Sign-in failed. Check your details and try again." (never says which field) | Nothing (M1 behaviour) |
| Broken, encrypted or text-less PDF; over the page or chunk cap; model mismatch; content missing | Document `failed` with the fixed message from `ingestion/errors.py`, on the first attempt | `jobs.last_error` = the message; INFO log with job, tenant and document IDs |
| Any other exception during prepare or complete (database blip, model load failure) | Document goes back to `queued`, then `failed` with "Indexing failed after N attempts" | `jobs.last_error` = `f"{type(e).__name__}: {e}"[:500]`; `logger.exception` |
| Worker killed or stuck past its lease | Document shows `processing` until the next poll after expiry, then `queued` (retry) or `failed` with "Indexing did not finish after N attempts" | WARNING log from `expire_leases` |
| Stale worker finishes after losing its lease | Nothing: the new owner's result stands | INFO "lease lost, work discarded" |
| Exception inside `record_failure` itself | Document stays `processing` until its lease expires, and then step 3 handles it | `logger.exception` |
| Exception in a whole `run_once` (for example, Neon unreachable) | Nothing until the next poll | `logger.exception`; the loop continues |
| Worker command without `APP_DATABASE_URL` | Exit code 1 and a one-line message | stderr only |

Logs never contain document text, bytes or `DATABASE_URL`. Engines keep `hide_parameters=True`.

## Security, privacy and isolation

| Rule (spec) | Where it is enforced |
|---|---|
| Upload only by an admin with `can_upload`, re-read each request | `require_upload_admin` on `POST /documents` (unchanged M1 guard) |
| CSRF on upload | App-wide `require_csrf` (unchanged) |
| Tenant and uploader never from the request | `api/documents.py` takes them only from `Principal`; extra form fields are not declared, so FastAPI ignores them (AC6 tests this) |
| Listing only by admins of the tenant; no bytes, hash, text or `last_error` | `require_role(ADMIN)`; `list_documents` selects named columns only; the `DocumentOut` Pydantic model has no such fields |
| Worker uses the app role only | `Worker` takes the engine from `open_database(settings)` (APP_DATABASE_URL only); `jobs/__main__.py` refuses to start without it; no code path in `jobs/` reads `database_url` (a unit test greps the package) |
| Every transaction sets the tenant | The worker opens every transaction on the three tables with `tenant_session(engine, tenant_id)`. Only the tenant-ID listing uses `transaction()`, on `tenants`, which has no RLS. `db/session.py` stays the only place that sets `app.tenant_id` (M1 test) |
| RLS forced, policy for reads and writes, no TRUNCATE | Migration 0003; `test_rls_catalog.py` finds new tables automatically from the catalog |
| No cross-tenant links | Composite FKs in 0003, because FK checks bypass RLS |
| Repository filters work without RLS | New probes in `test_repository_isolation.py` run as the app role and as CI's superuser |
| Hostile files | Body limit before parsing; content-based type check; page cap before text extraction; chunk cap before embedding; every pypdf exception caught and turned into a fixed message; parsing in a thread in the worker, never in the request |
| Fixed error text only | `documents.error` is written only from `ingestion/errors.py` constants or the two "after N attempts" templates |
| Bytes kept only until a final state | `set_document_status(..., clear_content=True)` in the fenced `indexed` and `failed` transactions and in lease-expiry failure |
| Document text never rendered as HTML | The SPA renders only titles and errors, as React text nodes; no `dangerouslySetInnerHTML` |

**Known gap (per spec):** prompt injection inside documents is not scanned until M6. Only the seeder and the author's upload admin can add documents.

**Body read before the guard:** FastAPI reads a multipart body before it runs dependencies, so an anonymous caller can make the server read up to `MAX_UPLOAD_BYTES + 64 KiB` before getting 401. Nothing is parsed beyond multipart and nothing is written. That's acceptable at a 2 MiB cap.

## Test strategy

Tests marked (first) are written and seen to fail before the code they cover (R41). The fake embedder (`support/embedders.py`) has `model_id = "test/fake-384"` and makes deterministic unit vectors from `sha256(salt + text)`. It counts calls and can be told to raise. Worker tests build `Worker(engine, settings, embedder_factory=..., index_model_id="test/fake-384")` with `job_backoff_base_seconds=0` unless the test is about backoff. `support/pdfs.py` builds minimal PDFs in code: two text pages, a blank page, a broken file, and an RC4-128-encrypted copy made with pypdf's `PdfWriter.encrypt`. RC4 needs no crypto extra; AES does ([pypdf: encryption](https://pypdf.readthedocs.io/en/stable/user/encryption-decryption.html)).

| Acceptance criterion | Test type (unit, integration, e2e) | What it checks |
| --- | --- | --- |
| AC1 | Integration, `test_migrations.py` (changed) | Up, down one step, up as the owner; the three tables exist; `pg_extension` has `vector` |
| AC2 (first) | Integration, `test_rls_catalog.py` (unchanged, now finds 6 tables), `test_rls_raw_sql.py::test_app_role_cannot_truncate` (parametrized via `TENANT_TABLES`) | RLS enabled and forced, policy for all commands, index leading on `tenant_id`; no `TRUNCATE` |
| AC3 (first) | Integration, `test_rls_raw_sql.py` (changed `insert_for_b`) | Raw `SELECT`/`UPDATE`/`DELETE` with no `WHERE` reach only tenant A; tenant B insert refused; B-targeted writes touch 0 rows |
| AC4 (first) | Integration, `test_foreign_keys.py` (changed) | Chunk or job pointing at another tenant's document fails with a FK error; deleting a document cascades |
| AC5 | Integration, `test_ingestion_schema.py` (new) | Catalog finds the HNSW index with `vector_cosine_ops` and the GIN index; `plainto_tsquery('english','refund')` matches an indexed "refunds" chunk; a second active job for a document raises `UniqueViolation` |
| AC6 (first, isolation part) | Integration, `test_documents_api.py` (new) | 202 + one document and one job with session tenant and uploader, even with forged form fields; 403 demo admin, customer and missing CSRF; 401 no session; row counts unchanged on refusals; `/auth/me` `can_upload` true/false |
| AC7 | Integration, `test_documents_api.py`; unit, `test_filetypes.py` (new) | 415 for `.txt`, fake PDF, invalid UTF-8 Markdown; 422 empty; 413 at `MAX_UPLOAD_BYTES + 1` (set small in the test); no rows |
| AC8 (first) | Integration, `test_documents_api.py` | Demo admin sees Veloura documents only; response keys are exactly the listed nine; customer 403 |
| AC9 | Integration, `test_worker_pipeline.py` (new) | Markdown reaches `indexed`, job `done`, `content` NULL, ordinals 0..n-1, `metadata.headings`, fake `model_id` |
| AC10 | Integration, `test_worker_pipeline.py`; unit, `test_loaders.py` (new) | Two-page PDF reaches `indexed`; chunk pages are {1, 2} |
| AC11 | Integration, `test_worker_pipeline.py`; unit, `test_loaders.py`, `test_chunking.py` (new) | Broken, encrypted, blank PDF fail on attempt 1 with their messages and no chunks; over `MAX_CHUNKS_PER_DOCUMENT` fails "Document too large" with fake embedder call count 0; NUL text indexes |
| AC12 (first) | Integration, `test_worker_leases.py` (new) | Expired lease with attempts < max: job and document `queued`, `run_after > now()`; after the owner moves `run_after` back, another worker indexes it |
| AC13 (first) | Integration, `test_worker_leases.py` | Expired at max: both `failed` with "did not finish" message; raising embedder: retries to max, then "Indexing failed after N attempts", and `GET /documents` shows that and not the exception text |
| AC14 (first) | Integration, `test_worker_leases.py` | Worker A `claim` → lease expired by owner SQL → B's `expire_leases` + `claim` → A's `complete` returns False and writes nothing → B's `complete` returns True; chunk embeddings match B's salt only |
| AC15 (first) | Integration, `test_worker_leases.py` | Two workers `drain()` concurrently (`asyncio.gather`) over 10 jobs: all `indexed`, every `attempts = 1` |
| AC16 | Integration, `test_worker_pipeline.py` | Re-queue an indexed document with the same bytes and drain: same chunk count, no duplicate `(document_id, ordinal)` |
| AC17 | Integration, `test_worker_pipeline.py` | Different `model_id`, 383-length vectors, tenant with other-model chunks: each `failed` with no new chunks |
| AC18 (first) | Integration, `test_worker_tenants.py` (new); unit, `test_worker_command.py` (new) | One drain over jobs in both tenants indexes all; each chunk's `tenant_id` equals its document's; `main()` with only `DATABASE_URL` returns 1 and builds no engine |
| AC19 | Integration, `test_worker_lifespan.py` (new); unit, `test_no_database.py` (changed) | Runs `app.router.lifespan_context(app)` with `WORKER_IN_PROCESS=true`, `WORKER_POLL_SECONDS=60` and a fake factory: the upload is indexed within 10 s; a factory whose first `run_once` raises still indexes a later job; no "Task was destroyed but it is pending" warning (pytest `-W error` for that test). With no database, the factory is never called and `/health` answers 200 in under 5 s |
| AC20 | Integration, `test_worker_command.py` | `main(["--drain"], settings, worker_factory=fake)` returns 0 and leaves no claimable job. The real `python -m supportops.jobs --drain` subprocess also runs in AC24 |
| AC21 | Unit, `test_worker_loop.py` (new) | With `run_once` patched to return False, a second call does not happen before `worker_poll_seconds`; after True, the next call starts without sleeping; `wake()` cuts the sleep short; `new_worker_id()` differs between two calls in one process (R15) |
| AC22 | Unit, `test_spike.py` (changed) | A subprocess importing `supportops.main` has none of fastembed, onnxruntime, pypdf, langchain_text_splitters or langchain_core in `sys.modules` |
| AC23 | Integration, `test_seed_documents.py` (new); unit, `test_seed_data.py` (changed) | Seed + drain (fake embedder): six documents `indexed`, ≤ 300 chunks; reseed adds no job and keeps chunk IDs; changing one `SeedDocument`'s bytes through a test copy of `TENANTS` re-queues only that one. The unit test splits the corpus with default settings (≤ 300 chunks) and checks the policy facts (30 days from delivery, delivered only, final sale excluded) |
| AC24 | Integration, marker `real_model`, `test_real_model.py` (new) | Seed, then the subprocess `python -m supportops.jobs --drain` with the real model; every vector has length 384, every `embedding_model` is `BAAI/bge-small-en-v1.5`, and every chunk is ≤ 512 tokens with `tokenizers.Tokenizer.from_file(<model dir>/tokenizer.json)` after `no_truncation()`. It skips locally when the model files are missing. With `REQUIRE_REAL_MODEL=1` (CI) it fails instead, and it appends "Real-model test: ran, N chunks" to `$GITHUB_STEP_SUMMARY` |
| AC25 | Unit (Vitest), `AdminPage.test.tsx` (changed), `client.test.ts` (changed) | Each status and error shown; polling stops when none is active; form hidden with demo note; upload sends `X-CSRF-Token` and `FormData`, refetches; 403/413/415 messages. `LoginPage.test.tsx` (changed) covers R37: success navigates, 401 shows the generic message |
| AC26 | Integration, `test_repository_isolation.py` (changed) | A probe for every new repository function, aimed at tenant B, as the app role and as the CI superuser; the coverage test fails without one; leak count 0 with more probes than M1 |
| AC27 | Unit, `test_config.py` (changed); CI wheel step; manual | New fields documented in `.env.example`; `check_wheels.sh` OK on three platforms; `/validate` checklist for R40 docs |
| AC28 | Manual (`/validate`) + `bash scripts/check.sh` | Test tasks precede code tasks in `tasks.md`; all checks pass |

**Two-tenant fixture additions** (`support/tenants.py`). For each tenant, the fixture adds an `indexed` document with one chunk (text containing "refunds", a fixed vector) and a `done` job. It also adds a `queued` document and job (bytes present, `run_after` in the past), which baits `claim_next_job`, and a `processing` job whose lease has expired, which baits `find_expired_job`. Both tenants share the same title and SHA-256, so a missing filter finds the other tenant's row.

**CI changes:** `ci_create_roles.sql` adds `CREATE EXTENSION IF NOT EXISTS vector;` (run as `postgres`, before migrations, in both jobs). The backend job adds `actions/cache` for `.models` (key: hash of `scripts/download_models.sh`), `bash scripts/download_models.sh`, and `REQUIRE_REAL_MODEL: "1"`.

## Alternatives considered

1. **The `pgvector` Python package for the column type.** The spec allows it, but it adds a dependency (and possibly numpy) to the import path of `supportops.main`. Writing and reading the `[x,y,…]` text form needs about 20 lines, so a local `UserDefinedType` is simpler to explain and keeps R31's import check easy.
2. **Uploading through `UploadFile` with a manual size check only (no `max_body_size`).** Without a body limit, Starlette would parse and spool any size of multipart body before the route could refuse it, so the server would not "stop reading once the cap is passed" (R9). The locked FastAPI has the router-level limit, so it is used, and the route still checks the exact file size.

## Risks and constraints

- **Neon compute.** The lifespan worker's first poll at startup and every poll wake Neon. Mitigation: wake-on-upload (R23) and a long `WORKER_POLL_SECONDS` in production. The local worker is meant to be used with `--drain`. A retry's backoff only takes effect at the next poll, so with a 600 s interval a retry can wait up to 10 minutes. That's acceptable for a demo, and the upload path never depends on it.
- **CPU in the API process.** Embedding runs in a thread with `ONNX_THREADS` threads, so the event loop keeps serving, but requests slow down during indexing. That's acceptable at demo scale (ADR-0006).
- **Memory.** The model loads only on the first job, so the API's idle memory is unchanged. After the first job, the process keeps bge-small (about 100-150 MB, measured in M0b's spike) until it restarts. There is no Render service, and Oracle comes next with more memory.
- **Lease length.** The 300 s lease must outlast the largest job (500 chunks, 200 pages). On a slow CPU a job can overrun it. The fence (R21) makes the late worker harmless, but the job is processed twice and uses an attempt. AC15 and AC14 cover the race. Raise `JOB_LEASE_SECONDS` if logs show "lease lost" on real documents.
- **Shutdown during embedding.** Cancelling the task doesn't stop a running thread. Shutdown waits for the current `embed` call to return (seconds). The claimed job stays `processing` until its lease expires and is then retried.
- **Seed files in the image.** The `.md` seed files must be inside the installed package. uv_build includes non-Python files under the module root. A unit test reads every `SeedDocument` through `importlib.resources`, and the image smoke run is unaffected because seeding isn't part of it.
- **Spec wording about the smoke run.** The spec says CI's container smoke run "starts the image with no database". In fact `scripts/smoke_container.sh` passes `APP_DATABASE_URL` (an unmigrated database) and `APP_ENV=development`, so `WORKER_IN_PROCESS` resolves to false there and the worker never starts. R16 is proven by `test_no_database.py` and AC19 instead. Decided in Q2: smoke run unchanged; the spec's wording is corrected.
- **The CI `deploy` job** still promotes `:latest` and skips the Render hook with a warning, because the secret isn't set. That's harmless and out of scope here. The Oracle feature replaces it.
- **Free tier storage.** Bytes are cleared after a final state, and the seed corpus is at most 300 chunks of 384 floats (about 0.5 MB with the HNSW index), well within Neon's 1 GB.

## ADRs needed

None. The departures from existing ADRs (bytes stored until indexed, no heartbeat, Oracle after M2) are recorded as dated "Revised" lines in ADR-0004, ADR-0006 and ADR-0023 under R40. The worker's per-tenant loop follows ADR-0013 and M1's cleanup task. The chunking parameters are settings that M3's evaluation will tune, and are recorded in the decision log rather than an ADR.

## Open questions

- **Q1** Decided: reseeding re-queues a seed document that is `failed` with an unchanged SHA-256 and no active job, so rerunning the seeder is the retry path. Applied in spec R34; the seeder's reseed logic and AC23's test cover this case.
- **Q2** Decided: leave the CI smoke run unchanged (worker off under `APP_ENV=development`); R16 is proven by AC19 and `test_no_database.py`. The spec's R16 rationale and Constraints are corrected.
- **Q3** Decided: heading lines stay in the chunk text (`strip_headers=False`) and the heading path is also stored in `metadata.headings`, so both the embedding and the full-text index see the section title. Applied in spec R26.
