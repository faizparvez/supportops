# Design 01: Memory spike and Render deploy

- **Spec:** [spec.md](spec.md)
- **Status:** Approved
- **Date:** 2026-12-15
- **Amended:** 2026-12-17: the trigger fired in CI (run 49863118740, `5c0c358`). The 512 MiB smokes are now report-only, a 2g reranker-on smoke gates CI, and Render runs with the reranker off. See spec "Amended".

## Summary

The spike is a small `supportops.spike` package that the FastAPI lifespan runs once at startup, and only when `SPIKE_ENABLED=true`. It imports the real dependency set, builds each object, runs each operation once, reads memory from `/proc` and cgroup files, and caches a report that `GET /spike` returns. A multi-stage `Dockerfile` with the models baked in is built and smoke-tested under `--memory 512m` in one new CI job. On `main`, the same job pushes that exact image to GHCR, and a deploy job calls Render's deploy hook pinned to the SHA tag. This is the simplest design because the measurement runs inside the same process Render serves (Render free has no shell), there's one image and one place that builds it, and nothing in the code knows which host it runs on.

## Components and files

| Component | Responsibility | Files (new or changed) | Requirements |
| --- | --- | --- | --- |
| Settings | Four new typed flags, plus `git_sha` set by the image build | `backend/src/supportops/config.py` (changed), `.env.example` (changed) | R5, R6, R9, R12 |
| Health timeout | DB ping bounded at 3 s connect and 4 s overall, still always 200 | `backend/src/supportops/db/engine.py` (changed: `CONNECT_TIMEOUT_SECONDS = 3`, new `to_libpq_url`), `backend/src/supportops/api/health.py` (changed: `PING_TIMEOUT_SECONDS = 4`) | R25 |
| App factory and lifespan | Takes optional `Settings`. Mounts `/spike` only when enabled. Imports the spike runner lazily and runs it once before `yield`. | `backend/src/supportops/main.py` (changed) | R6, R9, R10 |
| Spike report model | Pydantic models for the cached report (pydantic only, no heavy imports) | `backend/src/supportops/spike/__init__.py` (new, empty), `backend/src/supportops/spike/report.py` (new) | R7, R8, R9, R11 |
| Memory readers | Read `VmRSS`/`VmHWM` and cgroup v2 `memory.current`/`memory.peak`/`memory.max` with the standard library. Return `None` when missing. | `backend/src/supportops/spike/memory.py` (new) | R8 |
| Spike steps | One function per init or workload step. Each imports its heavy library inside the function body. Holds the model ids and the synthetic inputs. | `backend/src/supportops/spike/steps.py` (new) | R2, R5, R6, R7 |
| Spike runner | Runs the steps in order with timing and error capture, samples memory and builds `SpikeReport` | `backend/src/supportops/spike/runner.py` (new) | R6, R7, R8, R11 |
| `/spike` route | Returns `app.state.spike_report`. Does no work per request. | `backend/src/supportops/api/spike.py` (new) | R9, R10 |
| Dependencies | Real dependency set added with `uv add`, mypy overrides for untyped libraries | `pyproject.toml`, `uv.lock` (changed) | R2 |
| Wheel check | Resolves the runtime deps for the three target platforms with `--only-binary :all:` | `scripts/check_wheels.sh` (new), `scripts/check.sh` (changed), `.github/workflows/ci.yml` (changed: backend job step) | R3 |
| Model download | Idempotent fastembed download into `MODELS_DIR` | `scripts/download_models.sh` (new) | R4, R5 |
| Image | Multi-stage `linux/amd64` build: locked deps without the dev or eval groups, models baked in, non-root user, one uvicorn process on `$PORT` | `Dockerfile` (new), `.dockerignore` (new) | R5, R13, R14 |
| CI image job | Buildx with the GHA cache, checks on the image, two smoke runs under a memory cap, job summary, GHCR push on `main` | `.github/workflows/ci.yml` (changed: new `image` job), `scripts/smoke_container.sh` (new) | R15, R16, R18, R20 |
| Deploy job | On `main`, after all jobs pass, retags the SHA image as `latest` (`docker buildx imagetools create`, no rebuild), then calls the Render deploy hook with `imgURL` set to the SHA tag and accepts any 2xx | `.github/workflows/ci.yml` (changed: new `deploy` job) | R18, R20 |
| Render Blueprint | Image runtime, `plan: free`, `/health`, env vars with secrets as `sync: false` | `render.yaml` (new) | R19, R20 |
| Measurement scripts | One RSS table row over HTTP, and one timed cold start | `scripts/measure_rss.sh` (new), `scripts/measure_cold_start.sh` (new) | R21, R22 |
| Docs | Limits with source and date, measurements, decision, health timeouts, ADR-0022 wording, README deploy section, resume-map paths | `docs/adr/0023-deployment-render-oracle.md`, `docs/adr/0022-ci-github-actions.md`, `README.md`, `docs/04-resume-map.md` (changed) | R1, R23, R24, R25 |
| Tests | Unit tests for settings, spike on and off, caching, error sanitising, memory parsing, health timeout | `backend/tests/unit/test_config.py` (new), `backend/tests/unit/test_spike.py` (new), `backend/tests/unit/test_spike_memory.py` (new), `backend/tests/unit/test_health.py` (changed) | R8 to R12, R17, R25 |

**Requirement coverage, checked:**

| Req | Component | Verified by |
| --- | --- | --- |
| R1 | Docs (ADR-0023) | AC1 grep |
| R2 | Dependencies | AC2 `uv sync --locked` |
| R3 | Wheel check | AC2 `bash scripts/check_wheels.sh` (local and in CI) |
| R4 | Model download | AC3 run twice |
| R5 | Spike steps (`cache_dir`), Image (`HF_HUB_OFFLINE=1`) | AC4 CI smoke |
| R6 | Lifespan, runner, steps | AC5, AC6 CI smoke; `test_spike.py` |
| R7 | Runner, steps | AC5, AC6 |
| R8 | Memory readers | AC7 CI smoke; `test_spike_memory.py` |
| R9 | `/spike` route | AC8 unit test |
| R10 | App factory | AC9 unit test (subprocess) |
| R11 | Runner | AC10 unit test |
| R12 | Settings | AC11 unit test |
| R13 | Image | AC12 CI checks |
| R14 | `.dockerignore` | AC13 CI check |
| R15 | CI image job | AC14 |
| R16 | CI image job (`smoke_container.sh` exit codes) | AC14 |
| R17 | Tests use fakes; heavy imports are lazy | AC15 |
| R18 | GHCR push, deploy job | AC16 |
| R19 | `render.yaml` | AC16, AC23 |
| R20 | Secrets only in GitHub and Render | AC13 grep |
| R21 | `measure_rss.sh` | AC17 |
| R22 | `measure_cold_start.sh` | AC18 |
| R23 | ADR-0023 | AC19, AC24 |
| R24 | README, resume map | AC20 |
| R25 | Health timeout | AC21 unit test and grep |

## Interfaces

### Settings (`config.py`)

```python
class Settings(BaseSettings):
    ...  # existing fields unchanged
    spike_enabled: bool = False          # SPIKE_ENABLED
    reranker_enabled: bool = True        # RERANKER_ENABLED (ADR-0010)
    models_dir: Path = Path(".models")   # MODELS_DIR; the image sets /app/.models
    onnx_threads: int = Field(default=4, ge=1)  # ONNX_THREADS (ADR-0009)
    git_sha: str | None = None           # GIT_SHA; set by the image build, unset locally
```

`.env.example` gains the four variables, each with a one-line comment, plus a comment saying `GIT_SHA` is set by the image build.

### Database helpers (`db/engine.py`)

```python
CONNECT_TIMEOUT_SECONDS = 3  # was 5 (R25)

def to_libpq_url(sqlalchemy_url: str) -> str:
    """psycopg/LangGraph want postgresql://, SQLAlchemy wants postgresql+psycopg://."""
```

It uses `make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)`, the same conversion `backend/tests/integration/test_db.py` already uses. The test keeps its local copy; this feature doesn't refactor tests.

`api/health.py`: `PING_TIMEOUT_SECONDS = 4` (was 6). Nothing else changes, and the response stays `{"status": "ok", "db": "ok" | "error" | "not_configured"}`.

### App factory (`main.py`)

```python
def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the app; tests pass their own Settings instead of mutating the cached one."""
    # app.state.settings = settings or get_settings()
    # include health.router always; include spike.router only if settings.spike_enabled

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Run the spike once before serving (if enabled); dispose the DB pool on shutdown."""
    # started = time.perf_counter()
    # if app.state.settings.spike_enabled:
    #     from supportops.spike.runner import run_spike   # lazy import keeps R10 true
    #     app.state.spike_report = await run_spike(app.state.settings, started)
    # yield
    # dispose engine (unchanged)
```

`app = create_app()` stays at module level, so the uvicorn entrypoint `supportops.main:app` doesn't change.

### Spike report (`spike/report.py`)

```python
StepStatus = Literal["ok", "error", "skipped"]

class StepResult(BaseModel):
    status: StepStatus
    duration_ms: float | None   # None when skipped
    error: str | None           # exception class name only, or None

class SpikeReport(BaseModel):
    reranker_enabled: bool
    onnx_threads: int
    git_sha: str | None
    app_init_seconds: float          # lifespan start -> workload done (settle delay excluded)
    settle_seconds: float            # fixed delay before the steady sample
    rss_after_imports_mib: float | None
    rss_after_models_mib: float | None
    rss_steady_mib: float | None
    rss_peak_mib: float | None       # VmHWM, process high-water mark
    cgroup_current_mib: float | None
    cgroup_peak_mib: float | None
    cgroup_limit_mib: float | None   # memory.max; None if "max" or missing
    init: dict[str, StepResult]      # keys: imports, graph, presidio, embedder, reranker, llm_clients
    steps: dict[str, StepResult]     # keys: embed, rerank, presidio_analyze, db
```

These field names are final (AC7). The memory fields sit at the top level on purpose: `measure_rss.sh` reads them with `grep -o '"<name>":[^,}]*'`, so it needs neither `jq` (not in Git Bash) nor Python. `cgroup_limit_mib` is an addition the spec allows under R8 ("cgroup values"). On Render it shows the real container limit, which checks the 512 MiB reading (Q4) with evidence.

### Memory readers (`spike/memory.py`, standard library only)

```python
PROC_STATUS = Path("/proc/self/status")
CGROUP_DIR = Path("/sys/fs/cgroup")

def parse_proc_status_kib(text: str, key: str) -> int | None:
    """Pure parser for 'VmRSS:  123456 kB' lines; unit-tested without Linux."""
def rss_mib(path: Path = PROC_STATUS) -> float | None:     # VmRSS
def peak_rss_mib(path: Path = PROC_STATUS) -> float | None: # VmHWM
def cgroup_mib(name: str, base: Path = CGROUP_DIR) -> float | None:
    """memory.current / memory.peak / memory.max in MiB; None if missing, unreadable or 'max'."""
```

Every reader catches `OSError` and `ValueError` and returns `None`. That covers Windows, where `/proc` doesn't exist, and older kernels without `memory.peak` (added in Linux 5.19). Units: `/proc` reports kB (KiB) and cgroup files report bytes ([cgroup v2 docs](https://docs.kernel.org/admin-guide/cgroup-v2.html)). Both are converted to MiB and rounded to 0.1.

### Spike steps (`spike/steps.py`)

The module has no heavy imports at top level. Each function imports its library inside its body.

```python
EMBED_MODEL = "BAAI/bge-small-en-v1.5"
RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"
SPACY_MODEL = "en_core_web_sm"
# Synthetic inputs only (made-up name, example.com email, fake order id):
SAMPLE_TEXT = "Hi, I'm Jane Doe (jane.doe@example.com). Where is order VO-10423?"
RERANK_QUERY = "Where is my order?"
RERANK_DOCS = ["Orders ship within 2 business days.", "Our sneakers are vegan leather."]

def import_libraries() -> None
    # importlib.import_module on: langgraph.graph, langgraph.checkpoint.postgres.aio,
    # langchain_core, presidio_analyzer, presidio_anonymizer, spacy, fastembed,
    # langchain_groq, langchain_google_genai, psycopg
def build_graph() -> Any            # StateGraph(TypedDict state), one no-op node, START->node->END, .compile()
def build_analyzer() -> Any         # NlpEngineProvider({"nlp_engine_name": "spacy",
                                    #   "models": [{"lang_code": "en", "model_name": SPACY_MODEL}]})
                                    # -> AnalyzerEngine(nlp_engine=..., supported_languages=["en"])
def build_embedder(models_dir: Path, threads: int) -> Any   # TextEmbedding(EMBED_MODEL, cache_dir=str(models_dir), threads=threads)
def build_reranker(models_dir: Path, threads: int) -> Any   # TextCrossEncoder(RERANK_MODEL, cache_dir=..., threads=...)
def build_llm_clients() -> tuple[Any, Any]
    # ChatGroq(model="llama-3.3-70b-versatile", api_key=SecretStr("spike-placeholder"))
    # ChatGoogleGenerativeAI(model="gemini-2.5-flash-lite", google_api_key="spike-placeholder")
    # Constructed only; never invoked (Q4). The model ids are labels for construction, not a provider decision.
    # Built as ChatGroq(model_name=...): `model` is only an alias, which mypy can't see; same value at runtime.
def embed_once(embedder: Any) -> int          # len(next(iter(embedder.embed([SAMPLE_TEXT])))) == 384
def rerank_once(reranker: Any) -> list[float] # list(reranker.rerank(RERANK_QUERY, RERANK_DOCS))
def analyze_once(analyzer: Any) -> int        # len(analyzer.analyze(text=SAMPLE_TEXT, language="en"))
async def db_round_trip(libpq_url: str) -> None
    # async with await psycopg.AsyncConnection.connect(libpq_url, autocommit=True,
    #     row_factory=dict_row, connect_timeout=3) as conn:
    #     AsyncPostgresSaver(conn)          # constructed on the live connection; setup() never called
    #     await conn.execute("SELECT 1")
```

Library facts used:

- `TextEmbedding` and `TextCrossEncoder` take `cache_dir` and `threads` ([text_embedding.py](https://github.com/qdrant/fastembed/blob/main/fastembed/text/text_embedding.py), [text_cross_encoder.py](https://github.com/qdrant/fastembed/blob/main/fastembed/rerank/cross_encoder/text_cross_encoder.py)), and `rerank(query, documents) -> Iterable[float]`.
- With `HF_HUB_OFFLINE=1`, fastembed forces `local_files_only` and raises `ValueError` if the model isn't in `cache_dir`, instead of downloading ([model_management.py](https://github.com/qdrant/fastembed/blob/main/fastembed/common/model_management.py)).
- `AsyncPostgresSaver` on your own connection needs `autocommit=True` and `row_factory=dict_row` ([checkpoint-postgres README](https://github.com/langchain-ai/langgraph/tree/main/libs/checkpoint-postgres)).

The checkpointer is built inside the `db` step on purpose, because it needs the same live connection. So `db` covers both R6 ("construct `AsyncPostgresSaver` on a live connection") and R7 (`SELECT 1`). The connection is closed after the step, so the spike holds no idle Neon connection.

### Spike runner (`spike/runner.py`)

```python
SETTLE_SECONDS = 2.0

class InitFailed(Exception):
    """Raised for a workload step whose object failed to build; its class name is what the report shows."""

async def run_step(name: str, fn: Callable[[], Awaitable[T] | T]) -> tuple[StepResult, T | None]:
    """Time one step; on any exception log it in full and return status=error with the class name only."""

async def run_spike(settings: Settings, started_at: float) -> SpikeReport:
    """Initialise the real dependency set once, run each operation once, and snapshot memory (R6-R8)."""
```

Order inside `run_spike`:

1. `imports`, then sample `rss_after_imports_mib`.
2. `graph`, `presidio`, `embedder`, `reranker` (`skipped` if `reranker_enabled` is false), and `llm_clients`. Then sample `rss_after_models_mib`.
3. Workload: `embed`, `rerank` (`skipped` if disabled), `presidio_analyze`, and `db` (`skipped` if `database_url` is `None`).
4. Record `app_init_seconds = perf_counter() - started_at`.
5. `await asyncio.sleep(SETTLE_SECONDS)`, then sample steady RSS, peak RSS and the cgroup values.

Steps run directly on the event loop, with no thread offload, because nothing else is being served yet.

### HTTP

| Method | Path | Response | Status |
| --- | --- | --- | --- |
| GET | `/health` | `{"status": "ok", "db": "ok" \| "error" \| "not_configured"}`, answered in under 5 s | always 200 |
| GET | `/spike` | `SpikeReport` JSON (cached at startup) | 200 when enabled; 404 when `SPIKE_ENABLED=false` (route not mounted); 503 `{"detail": "spike report not ready"}` if `app.state` has no report (defensive only) |

Example `/spike` body (values illustrative):

```json
{"reranker_enabled":true,"onnx_threads":4,"git_sha":"647185e...","app_init_seconds":12.4,"settle_seconds":2.0,
 "rss_after_imports_mib":210.3,"rss_after_models_mib":380.1,"rss_steady_mib":392.0,"rss_peak_mib":405.7,
 "cgroup_current_mib":420.2,"cgroup_peak_mib":441.0,"cgroup_limit_mib":512.0,
 "init":{"imports":{"status":"ok","duration_ms":5300.1,"error":null}, "...":"..."},
 "steps":{"embed":{"status":"ok","duration_ms":41.2,"error":null},"rerank":{"status":"ok","duration_ms":30.5,"error":null},
          "presidio_analyze":{"status":"ok","duration_ms":18.9,"error":null},"db":{"status":"ok","duration_ms":120.4,"error":null}}}
```

### CLI scripts (bash, run from the repo root, LF endings)

| Command | Behaviour | Exit |
| --- | --- | --- |
| `bash scripts/check_wheels.sh` | For each of `x86_64-pc-windows-msvc`, `x86_64-manylinux_2_28` and `aarch64-manylinux_2_28` it runs `uv pip compile pyproject.toml --python-version 3.13 --python-platform "$p" --only-binary :all: > /dev/null` and prints `OK <platform>` or the uv error. `en_core_web_sm` stays the URL source that `uv add` writes to `[tool.uv.sources]`. `uv pip compile` respects `tool.uv.sources` unless `--no-sources` is passed ([uv CLI](https://docs.astral.sh/uv/reference/cli/)), and the source is a `py3-none-any` wheel, so `--only-binary :all:` accepts it. Uses no venv, so `UV_PROJECT_ENVIRONMENT` doesn't matter. | 0 if all three resolve, else 1 |
| `bash scripts/download_models.sh` | `MODELS_DIR` defaults to `.models`. `PYTHON` defaults to `venv/Scripts/python`, then `venv/bin/python`, then `python`. For each model id, inline Python first builds the model with `local_files_only=True`. On `ValueError` it logs `downloading <id>` and builds it again online. Otherwise it logs `skipping <id> (present)`. The model ids are defined in the script and checked against `steps.py` by a unit test. The script doesn't import `supportops`, so the Docker layer that runs it doesn't depend on the source code. | 0 when both models are present at the end |
| `bash scripts/smoke_container.sh <image> <true\|false>` (CI only) | Runs `docker run -d --network host --memory "$MEMORY_LIMIT" --memory-swap "$MEMORY_LIMIT" -e PORT=8080 -e SPIKE_ENABLED=true -e RERANKER_ENABLED=$2 -e HF_HUB_OFFLINE=1 -e DATABASE_URL=...`. Polls `/health` for up to 180 s, failing early if the container stops, until it gets 200 with `"db":"ok"`. Fetches `/spike` and uses `jq` (present on runners) to check every `init` and `steps` status is `ok` or `skipped`, that `.steps.rerank.status` matches the flag (`ok` or `skipped`), and that `.reranker_enabled` matches. Appends the `measure_rss.sh` row to `$GITHUB_STEP_SUMMARY`. Stops the container, checks `docker inspect -f '{{.State.OOMKilled}}'` is `false`, prints `docker logs` on failure, and removes it. **Amended 2026-12-17:** `ONNX_THREADS` (default 1) is passed through, and the label carries the memory limit. With `REPORT_ONLY=1`, any failure, including an OOM kill, is written to the summary row and the script exits 0. An OOM kill shows as `OOM-killed before /health`, or as `(OOM-killed)` after the verdict if the kill happens after `/spike`. | gating: non-zero on any failed check; `REPORT_ONLY=1`: 0 once a row is written |
| `bash scripts/measure_rss.sh <base-url> [label] [--header]` | Waits for `/health` 200 (up to 300 s, for Render wake-up), then `GET /spike` (exits 1 with "spike disabled" on 404). Prints one Markdown row: `\| label \| reranker \| after_imports \| after_models \| steady \| peak \| cgroup_peak \| steady_% \| peak_% \| verdict \|`. `MEMORY_LIMIT_MIB` defaults to 512 and `THRESHOLD_PCT` to 90. The percentages and verdict use `awk`. A `null` prints `n/a`, and the verdict is `N/A` if the value the trigger uses is null (Q3). The verdict compares **peak RSS** (`rss_peak_mib`, `VmHWM`) with `MEMORY_LIMIT_MIB × THRESHOLD_PCT / 100` = 460.8 MiB by default (Q1, Q4). | 0 when a row is printed, whether PASS or FAIL |
| `bash scripts/measure_cold_start.sh <base-url>` | Records `date +%s.%N`, then loops `curl -s --max-time 120 <base>/health` every 1 s for up to 300 s, until HTTP 200 and the body contains `"status":"ok"`. Prints `cold_start_seconds=<n> utc=<date -u +%FT%TZ>`. | 0 on success, 1 on timeout |

### Image (`Dockerfile`)

- **Builder stage.** `FROM python:3.13-slim-bookworm`. Copies the uv binary from `ghcr.io/astral-sh/uv:<pinned version>` and sets `UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0 UV_PROJECT_ENVIRONMENT=/opt/venv` ([uv Docker guide](https://docs.astral.sh/uv/guides/integration/docker/)). Then:
  1. `COPY pyproject.toml uv.lock README.md` (uv_build reads the `readme`)
  2. `uv sync --locked --no-default-groups --no-install-project --no-editable`. `--no-default-groups` drops `dev`, and `eval` was never a default group.
  3. `COPY scripts/download_models.sh` and run it with `MODELS_DIR=/app/.models PYTHON=/opt/venv/bin/python`
  4. `COPY backend/src`, then `uv sync --locked --no-default-groups --no-editable`

  This order means editing the code doesn't download the models again.
- **The venv lives at `/opt/venv`, outside `WORKDIR /app`** (revised after the first CI run, where `/app/venv` tripped the AC13 `test ! -d venv` check). A `venv/` inside `/app` can then only come from the build context, so the check still catches a leaked dev venv. Both stages use the same path because a venv's script shebangs hard-code it.
- **Runtime stage.** The same base image, so the venv's interpreter path matches.
  - `WORKDIR /app`, stated explicitly in this stage (a stage's `WORKDIR` isn't inherited from the builder stage). The AC13 checks (`test ! -e .env`, `test ! -d venv`) and relative paths run from here.
  - `useradd --uid 10001 app`
  - `COPY --from=builder` for `/opt/venv` and `/app/.models`, without `--chown`: root-owned and read-only to `app` (review SR1); `/home/app` is the only writable path
  - `ARG GIT_SHA` declared last, so it doesn't invalidate the cache
  - `ENV PATH=/opt/venv/bin:$PATH MODELS_DIR=/app/.models HF_HUB_OFFLINE=1 GIT_SHA=$GIT_SHA PORT=10000 PYTHONUNBUFFERED=1`
  - `USER app`, `EXPOSE 10000`
  - `CMD ["sh", "-c", "exec uvicorn supportops.main:app --host 0.0.0.0 --port \"$PORT\" --workers 1"]`

  `CMD` rather than `ENTRYPOINT`, so `docker run <image> id -u` works (AC12).
- **`.dockerignore` is an allowlist:** `*`, then `!pyproject.toml`, `!uv.lock`, `!README.md`, `!backend/src/**`, `!scripts/download_models.sh`. This keeps out every path R14 lists (`.env*`, `venv/`, `.venv/`, `.models/`, `node_modules/`, `frontend/`, `docs/learning/`, caches), plus any file added later.

### CI (`.github/workflows/ci.yml`)

- **`backend` job:** a new step `bash scripts/check_wheels.sh` after `uv sync --locked`.
- **New `image` job.**
  - Same Postgres service as `backend`. Job-level `permissions: {contents: read, packages: write}`; the workflow default stays `contents: read`.
  - `docker/setup-buildx-action@v3`, then `docker/build-push-action@v6` with `platforms: linux/amd64`, `load: true`, `tags: supportops:ci`, `build-args: GIT_SHA=${{ github.sha }}`, `cache-from: type=gha`, `cache-to: type=gha,mode=max`.
  - Checks:
    - `docker image inspect -f '{{.Os}}/{{.Architecture}}'` equals `linux/amd64`
    - `docker run --rm supportops:ci id -u` is not `0`
    - `docker run --rm supportops:ci sh -c 'test ! -e .env && test ! -d venv && test ! -d frontend'`
  - **Smokes (amended 2026-12-17; every run uses `ONNX_THREADS=1`, the `render.yaml` value):**
    1. **Gate:** `MEMORY_LIMIT=2g bash scripts/smoke_container.sh supportops:ci true`, with the full checks. An OOM kill, a step error or a `/health` timeout fails the job. **2g is a stand-in until the Oracle feature sets this to the VM's real memory limit.**
    2. **Report only:** `MEMORY_LIMIT=512m REPORT_ONLY=1 ... true`, then `... false`, both with `if: ${{ !cancelled() }}`. They record Render's limit; an OOM kill is written as `OOM-killed` in the summary row, and the job doesn't fail.
    3. The image-size step also runs with `!cancelled()`.
  - **History.**
    - Run 49857190278 (`c90076f`): the 512m reranker-on smoke was OOM-killed about 6 s after start, before `/health`.
    - 2026-12-16 deviation: `ONNX_THREADS=1`, the reranker-off smoke on `!cancelled()`, a report-only 2g diagnostic step, and per-step RSS log lines (`Spike step <name> <status>: rss=… peak=…`), so a killed container's log shows the last step reached.
    - Run 49863118740 (`5c0c358`) then measured the trigger (ADR-0023). The 2g gate replaces the diagnostic step.
    - Memory optimisation stays out of scope (spec).
  - The uncompressed size (`docker image inspect -f '{{.Size}}'`, in MiB) goes to the job summary.
  - **Only on `push` to `main`:**
    - `docker/login-action@v3` to `ghcr.io` with `GITHUB_TOKEN`
    - tag and push `ghcr.io/${GITHUB_REPOSITORY,,}:${GITHUB_SHA}` only. This job never pushes `:latest`.
    - the compressed size (the sum of the layer sizes from `docker buildx imagetools inspect --raw`) goes to the summary
  - The image carries the label `org.opencontainers.image.source=https://github.com/${{ github.repository }}`, so GHCR links the package to the repo.
- **New `deploy` job:**
  - `needs: [backend, frontend, image]`, with `if: github.event_name == 'push' && github.ref == 'refs/heads/main'`. Job-level `permissions: {contents: read, packages: write}`, needed for the retag.
  - It builds `IMG=ghcr.io/${GITHUB_REPOSITORY,,}:${GITHUB_SHA}`.
  - **Promote to `latest`:** `docker/setup-buildx-action@v3`, `docker/login-action@v3` to `ghcr.io` with `GITHUB_TOKEN`, then `docker buildx imagetools create --tag ghcr.io/${GITHUB_REPOSITORY,,}:latest "$IMG"`. This writes a new tag pointing at the existing manifest in the registry, without pulling or rebuilding, so `latest` is byte-identical to the tested SHA image and only moves after every job has passed.
  - It URL-encodes `IMG` with `jq -rn --arg v "$IMG" '$v|@uri'`.
  - Then it runs `curl -sS -o /dev/null -w '%{http_code}' -X POST "${RENDER_DEPLOY_HOOK_URL}&imgURL=${ENC}"` and accepts any **2xx** code (`[[ "$code" =~ ^2[0-9][0-9]$ ]]`); anything else fails the job.
  - The hook URL comes from the `RENDER_DEPLOY_HOOK_URL` repository secret. If the secret is empty, the job fails with "RENDER_DEPLOY_HOOK_URL not set" and prints nothing else.
  - Render requires the `imgURL` value to be URL-encoded, and all of it except the tag must match the service's image URL ([Render deploy hooks](https://render.com/docs/deploy-hooks)).

### Render Blueprint (`render.yaml`)

```yaml
services:
  - type: web
    name: supportops-api
    runtime: image
    image:
      url: ghcr.io/<owner>/supportops:latest   # public package: no creds block
    plan: free
    healthCheckPath: /health
    envVars:
      - key: APP_ENV
        value: production
      - key: DATABASE_URL         # Neon `prod` branch (Q5)
        sync: false
      - key: CORS_ORIGINS
        value: "[]"   # no browser origin until the real SPA origin arrives in M9 (localhost is rejected outside development)
      - key: SPIKE_ENABLED
        sync: false               # toggled in the Render dashboard while measuring (Q2)
      - key: RERANKER_ENABLED
        sync: false
      - key: ONNX_THREADS
        value: "1"                # Render free has 0.1 CPU: more threads only contend
```

`ONNX_THREADS=1` is the production setting, so the Render measurements are taken with it. ADR-0023's measurements record the `onnx_threads` value from the `/spike` report next to each row; CI keeps the default of 4 unless the image job sets it, and the table says which value each row used.

For image services, `autoDeployTrigger` has no effect ([Blueprint spec](https://render.com/docs/blueprint-spec)), so the deploy hook is the only deploy trigger. Render sets `PORT`, and the image's default matches Render's 10000 anyway.

**R18 fallback** (only if the free plan can't run an image-backed service):

- `runtime: docker` with `dockerfilePath: ./Dockerfile`
- the `image` block is removed
- the GHCR push steps and the `deploy` job are removed
- the change is noted in ADR-0023

## Data changes

None. The spike creates no tables and no rows, and never calls `AsyncPostgresSaver.setup()`. No Alembic migration. The new Neon `prod` branch is created by the author in the Neon console. It's empty, and it's an external account step, not a schema change.

## Flow

```mermaid
sequenceDiagram
    participant GA as GitHub Actions (image job)
    participant C as Container (uvicorn + lifespan)
    participant PG as Postgres (CI service / Neon prod)
    participant R as GHCR
    participant RD as Render
    GA->>GA: buildx build linux/amd64 (deps, models baked, GIT_SHA)
    GA->>C: docker run --memory 512m --memory-swap 512m SPIKE_ENABLED=true RERANKER_ENABLED=true
    C->>C: lifespan: imports -> rss_after_imports
    C->>C: graph, presidio(en_core_web_sm), embedder, reranker, llm clients -> rss_after_models
    C->>C: embed, rerank, presidio analyse
    C->>PG: connect (3 s), AsyncPostgresSaver(conn), SELECT 1, close
    C->>C: app_init_seconds; settle 2 s; steady/peak/cgroup
    GA->>C: GET /health (poll) -> 200 db=ok
    GA->>C: GET /spike -> cached report; assert statuses; OOMKilled=false
    GA->>GA: repeat with RERANKER_ENABLED=false; job summary
    GA->>R: image job: push :<sha> (main only)
    GA->>R: deploy job: imagetools create :latest from :<sha>
    GA->>RD: deploy job: POST hook &imgURL=ghcr.io/...:<sha>
    RD->>R: pull :<sha>
    RD->>C: start; health check GET /health (5 s timeout)
```

1. A PR or push triggers CI. `backend` runs lint, types, tests and the wheel check. `image` builds the image with the GHA layer cache. A build error fails the job (R16).
2. The image job checks the platform, the non-root UID and the files missing from the image, then starts the gating container under `--memory 2g` with the reranker on (amended 2026-12-17).
3. In the container, `create_app()` mounts `/spike` because `SPIKE_ENABLED=true`. The lifespan lazy-imports `spike.runner` and runs `run_spike`. Each step goes through `run_step`, which catches any exception (step `error`, class name only, full traceback logged). So startup always finishes, and uvicorn then binds the port.
4. If an init step failed, its dependent workload step is recorded as `error` with `InitFailed`. If `DATABASE_URL` is unset, `db` is `skipped`.
5. `smoke_container.sh` polls `/health`. If the container stops first (OOM or crash) it fails immediately. After 180 s it fails on the timeout.
6. It reads `/spike` and fails on any `error` status. It stops the container and fails if `OOMKilled` is `true`.
7. Steps 2 to 6 run twice more under `--memory 512m` with `REPORT_ONLY=1`, with the reranker on and then off. Their rows, which show `OOM-killed` explicitly where it happens, and the uncompressed size go to the job summary. Neither these runs nor crossing the threshold fails the job (R16, Q6 of the spec, amended 2026-12-17).
8. On `main`, the image job pushes only the SHA tag. When `backend`, `frontend` and `image` have all passed, `deploy` retags that SHA image as `latest` with `docker buildx imagetools create` (no rebuild), then calls the hook with the SHA tag. A non-2xx response fails the job; the most common cause is a 400 for a bad `imgURL`.
9. Render pulls the public image and starts it. With `SPIKE_ENABLED=false` (the normal state) startup is only the FastAPI app. `/health` answers within 4 s even while Neon is waking, so Render doesn't restart the instance.
10. To measure, the author sets `SPIKE_ENABLED=true` (with `RERANKER_ENABLED=false`) in the Render dashboard, which restarts the service. They then run `measure_rss.sh` and `measure_cold_start.sh` at least 3 times, each after 16 or more idle minutes. If the spike-on service is OOM-killed or crash-loops, that is recorded as the result and `SPIKE_ENABLED` is set back to `false` at once. The results go into ADR-0023, and the flag is set back to `false` (amended 2026-12-17; reranker-on was OOM-killed in CI, so it isn't run on Render).

## Error handling

| Failure | What the caller sees | What is logged |
| --- | --- | --- |
| A spike init or workload step raises | `/spike` shows that step as `{"status": "error", "error": "<ClassName>"}`. `/health` stays 200. | `logger.exception("Spike step %s failed", name)` with the full traceback (server only) |
| Embedder or reranker init failed, so its workload step can't run | The step shows `error` with `"InitFailed"` | The original init exception (already logged) |
| Model missing in the image (`HF_HUB_OFFLINE=1`) | `embedder` or `reranker` init shows `error`, `ValueError`. The CI smoke run fails. | fastembed's "Could not find model in cache_dir" plus the traceback |
| `DATABASE_URL` unset with the spike on | `db` is `skipped`, and `/health` reports `db: not_configured` | Nothing |
| DB unreachable or slow (Neon waking) | `db` step `error` (`OperationalError` or `TimeoutError`). `/health` returns 200 with `db: error` within 4 s. | The traceback in `check_db` or the spike |
| Memory file missing (Windows, old kernel, no cgroup v2) | That field is `null` | Nothing (expected on some platforms) |
| `/spike` called with the spike off | 404 `{"detail": "Not Found"}` | Nothing |
| OOM kill in CI | The smoke script prints `OOMKilled=true` and the container logs, and the job fails | Docker state and logs |
| `/health` never reaches 200 in CI | The job fails after 180 s and prints the container logs | Container logs |
| GHCR push denied (package not public or no `packages: write`) | The image job fails on `main` | The Actions log; no secret appears |
| Deploy hook missing or non-2xx | The deploy job fails with the HTTP code only | The HTTP code; GitHub masks the URL |
| Render can't pull the image (package still private) | The deploy fails in the Render dashboard | Render deploy log |
| `measure_rss.sh` gets a 404 from `/spike` | It prints "spike disabled at <url>" | Exit 1 |
| `measure_cold_start.sh` times out after 300 s | It prints "timeout" | Exit 1 |

## Security, privacy and isolation

- **No exception text in responses (R11).** `run_step` stores only `type(exc).__name__`. The message, the DSN and the traceback go to `logger.exception` on the server only. AC10 proves it with a fake DSN in the exception message.
- **No per-request work on `/spike` (R9).** The route only reads `app.state.spike_report`. There's no request input, so it offers no injection or amplification path. AC8 proves the step functions are called exactly once.
- **Off by default (R10).** `spike_enabled` defaults to `False`, and when it's off the router isn't mounted, so `/spike` returns 404. The heavy modules are imported only inside `steps.py` functions, and `steps.py` is reached only through the lazy import in the lifespan. AC9 checks `sys.modules` in a clean subprocess.
- **No tenant data, no ADR-0011 trigger.** The spike only runs `SELECT 1` and constructs `AsyncPostgresSaver` without `setup()`, `aget` or `aput`. No graph state is read or resumed, so the ownership guard isn't involved.
- **Synthetic input only.** `SAMPLE_TEXT` and the rerank strings are constants in `steps.py`, with a made-up name, an `example.com` email and a fake order id. Presidio results are counted and never logged.
- **Secrets (R20).**
  - The Neon `prod` URL is a Render env var (`sync: false`, no value in `render.yaml`).
  - The deploy hook URL is the `RENDER_DEPLOY_HOOK_URL` Actions secret, used only inside a `curl` argument with `-sS` (no `-v`) and output reduced to the HTTP code.
  - GHCR uses the built-in `GITHUB_TOKEN`, so there's no stored registry token.
  - The CI DSN points at the throwaway service container (`postgres:postgres`), as the `backend` job already does.
  - The `.dockerignore` allowlist means `.env` can never enter the image (AC13).
- **Least privilege.**
  - The workflow default stays `contents: read`. Only the `image` job adds `packages: write`.
  - The container runs as UID 10001 (AC12).
  - Pull requests from forks get a read-only token, and the push steps are gated to `push` on `main` anyway.
- **Database separation (Q5 of the spec).** The Render `DATABASE_URL` is the Neon `prod` branch. CI uses its own service container. `conftest.py` keeps tests on `TEST_DATABASE_URL`.
- **Health contract (R25).** `/health` keeps the always-200 contract. `connect_timeout=3` (libpq) and `asyncio.timeout(4)` keep it within Render's 5 s check ([Render health checks](https://render.com/docs/health-checks)).

## Test strategy

Unit tests use fake step functions, monkeypatched on `supportops.spike.steps`, so no model loads and no network is used (R17). They run the lifespan with `async with app.router.lifespan_context(app):`, because httpx's `ASGITransport` doesn't run lifespan events, and they set `runner.SETTLE_SECONDS = 0`.

| Acceptance criterion | Test type (unit, integration, e2e) | What it checks |
| --- | --- | --- |
| AC1 | Command (doc check) | `grep -n "512" docs/adr/0023-deployment-render-oracle.md` shows the pricing URL and/or "Render dashboard", a check date, and the threshold in MiB. The RAM figure isn't attributed to `/docs/free`. |
| AC2 | Command (CI and local) | `export UV_PROJECT_ENVIRONMENT=venv && uv sync --locked` on Windows Git Bash and in CI; `bash scripts/check_wheels.sh` prints `OK` for all three platforms |
| AC3 | Command (manual) | `MODELS_DIR=$(mktemp -d) bash scripts/download_models.sh` exits 0 and both model directories exist. A second run logs `skipping` twice and exits 0. |
| AC4 | e2e (CI container) | `smoke_container.sh` with `HF_HUB_OFFLINE=1` and no volume: `embed` and `rerank` are `ok` |
| AC5 | e2e (CI container) | Reranker on: `/spike` 200, all four `steps` `ok` with a numeric `duration_ms`, all `init` `ok` |
| AC6 | e2e (CI container) | Reranker off: `steps.rerank` and `init.reranker` `skipped`, the other steps `ok`, `reranker_enabled == false` |
| AC7 | e2e (CI container) and unit | `jq` asserts the four `rss_*_mib` fields and `app_init_seconds` are numbers, and the `cgroup_*` fields are number or null. `test_spike_memory.py`: `parse_proc_status_kib` on sample text, readers return `None` for missing paths and for `max`. |
| AC8 | unit | `test_spike_report_is_cached`: counting fakes, lifespan once, `GET /spike` twice, every fake's call count is 1, both responses equal |
| AC9 | unit | `test_spike_disabled_returns_404` (in-process, `create_app(Settings(spike_enabled=False))`). `test_spike_off_imports_no_heavy_modules` runs a subprocess `[sys.executable, "-c", ...]` with `cwd=tmp_path` (no `.env`) and `SPIKE_ENABLED` removed from the env. It asserts `fastembed`, `spacy`, `presidio_analyzer` and `langgraph` aren't in `sys.modules` after `create_app()`. A subprocess is used because other tests in the same process may have imported them. |
| AC10 | unit | `test_spike_step_error_is_sanitised`: the fake `db_round_trip` raises `RuntimeError("postgresql://user:secret@db.example/x")`. `steps.db == {"status": "error", "error": "RuntimeError", ...}`, the `/spike` body doesn't contain `secret@db.example`, `/health` returns 200, and `caplog` holds the full message. |
| AC11 | unit | `test_config.py`: defaults (`spike_enabled=False`, `reranker_enabled=True`, `onnx_threads=4`, `models_dir=Path(".models")`), parsing from `monkeypatch.setenv`, `ONNX_THREADS=0` rejected. It reads `.env.example` and asserts each of the four names is present. |
| AC12 | e2e (CI) | `docker image inspect` gives `linux/amd64`, `id -u` isn't 0, `/health` answers on `PORT=8080` |
| AC13 | e2e (CI) and command | The `sh -c 'test ! -e .env && ...'` check exits 0. `grep -rn "api.render.com/deploy\|neon.tech" --exclude-dir=venv --exclude-dir=node_modules .` finds only placeholders. |
| AC14 | e2e (CI) | The image job is green on the PR. The summary has the 2g gating row, both 512m report-only rows (numbers or `OOM-killed`) and the size. The gating run logs `OOMKilled=false` (amended 2026-12-17). |
| AC15 | unit | `venv/Scripts/python -m pytest -m "not integration"` with no `.models/`. The fakes mean no model is built. |
| AC16 | Manual (after merge) | `curl -s https://<service>.onrender.com/health` gives `{"status":"ok","db":"ok"}`. With the spike on and the reranker off, `/spike` `git_sha` equals the merge commit SHA. If that run is OOM-killed or crash-loops, the check is recorded as not met with the reason, and the spike is turned off at once (amended 2026-12-17). |
| AC17 | Manual | `bash scripts/measure_rss.sh http://localhost:8000` (local, spike on) and against the Render URL: one well-formed row, exit 0 |
| AC18 | Manual | `bash scripts/measure_cold_start.sh https://<service>.onrender.com` after 16 or more idle minutes prints `cold_start_seconds=` and exits 0 |
| AC19 | Command (doc check) | ADR-0023 "Measurements (M0b)" (amended 2026-12-17): the three CI rows with per-step RSS (filled now, T19a), the Render reranker-off row, and the Render reranker-on row marked "not run: OOM-killed in CI", each with its `ONNX_THREADS` value, cold-start median, minimum and maximum with the note that they were taken with `SPIKE_ENABLED=true`, both sizes, date, SHA, and the decision sentence ending "Oracle planned before M2" |
| AC20 | Command (doc check) | README deploy section names the three scripts. `grep -n "…" docs/04-resume-map.md` has no M0b hits. |
| AC21 | unit | `test_health_answers_within_5s_when_db_hangs`: `ping` patched to sleep 60 s, the real `PING_TIMEOUT_SECONDS`, `GET /health` through the client returns 200 with `db == "error"`, and `perf_counter` elapsed is under 5 s (about 4 s per run). `grep` finds "3 s" and "4 s" in ADR-0023. |
| AC22 | Command (doc check) | `grep -n "multi-arch" docs/adr/0022-*.md` finds nothing, and the new `linux/amd64` wording is present |
| AC23 | unit | `test_render_yaml`: plain text checks on `render.yaml` for `plan: free` and `healthCheckPath: /health`, and every `sync: false` entry has no `value:`. It uses no YAML library, to avoid a new dependency. |
| AC24 | Command (doc check) | ADR-0023 records Render `app_init_seconds` and the note that it's part of every cold start |

Extra unit tests: `test_model_ids_match_download_script` (`EMBED_MODEL` and `RERANK_MODEL` appear in `scripts/download_models.sh`), and `test_to_libpq_url` (the driver is swapped and the password and query are kept).

## Alternatives considered

1. **Render builds from the `Dockerfile` (spec Q1 option b).** Simpler, with no registry and no hook. Not chosen as the primary path because the deployed image wouldn't be byte-identical to the one CI smoke-tested under the memory cap, and every deploy would use Render's limited free build pipeline. It remains the documented fallback (R18).
2. **A standalone measurement script (`python -m supportops.spike`) instead of a lifespan hook.** Easier to reason about, but Render free has no shell or SSH, so a script can't run in the host's container, and its memory wouldn't include the FastAPI and uvicorn process anyway. Measuring inside the served process is the only way to get Render's own numbers over HTTP.

## Risks and constraints

- **0.1 CPU startup.** Loading spaCy, Presidio and two ONNX sessions at 0.1 CPU may take tens of seconds or more. That's well inside Render's 15-minute deploy window, but it adds to every cold start while the spike is on. Mitigation: it's measured (`app_init_seconds`, AC24). With the spike off, startup is only the FastAPI app.
- **Docker cgroup vs Render.**
  - CI's `--memory 512m --memory-swap 512m` approximates Render. Without `--memory-swap`, Docker allows as much swap as the memory limit, which would hide an OOM ([Docker resource constraints](https://docs.docker.com/engine/containers/resource_constraints/)).
  - cgroup `memory.current` includes page cache, so it reads higher than RSS. The trigger uses peak RSS (Q1), and cgroup values are reported only.
  - The decision uses Render's numbers (spec Q6).
- **Missing wheels.** spaCy's compiled dependencies (`blis`, `thinc`, `cymem`, `preshed`, `murmurhash`, `srsly`) and fastembed's (`onnxruntime`, `tokenizers`, `py-rust-stemmers`) must have cp313 wheels for all three platforms. `check_wheels.sh` fails fast. If one is missing, the build stops and the author is told (R3).
- **mypy strict on untyped libraries.** `presidio_*`, `spacy` and `fastembed` may have no `py.typed`. Mitigation: a `[[tool.mypy.overrides]]` with `ignore_missing_imports = true` scoped to those modules only. Step functions return `Any` at that boundary.
- **Hugging Face download flakiness in CI.** The models layer depends only on the lockfile and the script, so the GHA cache reuses it. A cold-cache failure is a re-run, not a design issue.
- **The GHCR package is private on first push.** Render can't pull it until the author sets it to public once (listed in the spec's dependencies). The first deploy hook may fail. Documented in the README deploy section.
- **`latest` only moves after every job passes.** The image job pushes only the SHA tag; the `deploy` job promotes that same manifest to `latest` with `docker buildx imagetools create` once `backend`, `frontend` and `image` are green. So `latest` (the Blueprint's default URL, used if the service is recreated) never points at an image whose other checks failed. Remaining risk: if the retag succeeds but the hook call fails, `latest` is ahead of what Render runs until the next successful deploy; the job fails visibly in that case.
- **Concurrency cancelling.** `cancel-in-progress` can cancel a `main` deploy when a newer push arrives. The newer run deploys its own SHA, so this is acceptable.
- **uvloop in the container.** `uvicorn[standard]` picks uvloop on Linux, and psycopg async works on it, because it's selector-based and not Proactor. The Windows `selector_loop` flag stays local only.
- **Free-tier quotas.** CI minutes are free on a public repo. GHCR is free for public packages. Render gives 750 instance-hours a month. Image size, roughly 1 GB or less uncompressed, is measured and reported.

## ADRs needed

None new. The spec's decisions fall under existing ADRs, which this feature revises:

- **ADR-0023:**
  - the confirmed limits with source and date (R1)
  - the GHCR plus deploy-hook pipeline and its fallback (R18)
  - the 3 s / 4 s health timeouts (R25)
  - the "Measurements (M0b)" section and decision (R23, AC24), which also records:
    - the `ONNX_THREADS` value used for each row (`1` on Render, the production setting)
    - that the cold-start runs were taken with `SPIKE_ENABLED=true`, so the models load at startup and the cold-start number includes model loading (an upper bound for a spike-off service)
  - the trigger definition: peak RSS with the reranker on, against 90% of 512 MiB = 460.8 MiB, checked against `cgroup_limit_mib` read on Render (Q1, Q4)
  - amended 2026-12-17: the outcome "Oracle planned before M2". ADR-0023 records only the measurements and that plan. Per `docs/adr/README.md`, the host switch is a **new ADR that supersedes ADR-0023's host decision**, written by the Oracle migration feature, not by this one.
- **ADR-0022:** "`linux/amd64` image build and container smoke test; `arm64` added with an Oracle switch" (AC22).

## Open questions

- **Q1** Decided: **peak RSS** (`VmHWM`) with the reranker on decides PASS/FAIL. An OOM kill happens at the peak, so this is the cautious reading. Steady RSS and the cgroup values are reported only.
- **Q2** Decided: `SPIKE_ENABLED` and `RERANKER_ENABLED` are declared in `render.yaml` with `sync: false` and toggled in the Render dashboard. A toggle restarts the same image with no commit or CI run. Each toggle and its date are noted in ADR-0023's measurements section, so the runs can still be traced.
- **Q3** Decided: when a value is `null` (a local Windows run), `measure_rss.sh` prints `n/a` and the verdict `N/A`. A well-formed row meets AC17 for the local run; the PASS/FAIL evidence comes from CI and Render. Spec AC17 is updated to match.
- **Q4** Decided: "512 MB" is read as **512 MiB**, giving a 460.8 MiB threshold that matches Docker's `--memory 512m`. It is checked against `cgroup_limit_mib` read on Render, and any difference is noted in ADR-0023.
