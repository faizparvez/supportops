# Spec 01: Memory spike and Render deploy

- **Status:** Approved
- **Branch:** feat/01-m0b-memory-spike-render-deploy
- **Roadmap milestone:** M0b: Memory spike + Render deploy
- **Date:** 2026-12-14
- **Amended:** 2026-12-17, after CI run 49863118740 on `5c0c358` measured the trigger. With the reranker on, the spike was OOM-killed at 512 MiB; a 2g run peaked at 592.0 MiB. With the reranker off it peaked at 493.2 MiB (96.3%). ADR-0023's trigger fired, so the author decided to plan Oracle before M2 and keep Render for the skeleton until then. Changed: R15, R16, R19, R22, R23, AC14, AC16, AC17, AC18, AC19, AC24, Q6.

## Overview

This feature answers the biggest hosting question before any product code exists: does the real dependency set fit on Render's free web service? It's for the author, who is choosing the host, and for anyone reviewing the project later, who can see the measured evidence. The "real dependency set" is LangGraph + LangChain with the Postgres checkpointer, Presidio + spaCy `en_core_web_sm`, the fastembed embedder (bge-small) and reranker (MiniLM-L6), and SQLAlchemy + psycopg talking to Neon.

The feature adds four things:

- a container image with the models baked in, built in GitHub Actions and never on the laptop
- a flag-gated spike that loads that dependency set, runs one of each operation and reports memory
- a live deploy of the skeleton API on Render
- the measurements (RSS with the reranker on and off, cold start, image size) and the Render-vs-Oracle decision, written into ADR-0023

It's needed now because every later milestone (M2 ingestion, M3 retrieval, M6 Presidio) assumes these libraries fit on the host. If they don't, it's much cheaper to find out before that code exists (roadmap M0b, ADR-0023).

## Depends on

- **M0a (done):** FastAPI app factory (`backend/src/supportops/main.py`), `GET /health` with the always-200 contract and the `db` field (ADR-0023 "Health check contract"), the settings module (`config.py`), the async engine (`db/engine.py`), the CI workflow (`.github/workflows/ci.yml`) with a `pgvector/pgvector:pg17` service, and `scripts/check.sh`.
- **`.models/` already gitignored** (`.gitignore`, line 25).
- **External accounts the author must have before building:**
  - a Render account (free, no card)
  - a new Neon `prod` branch for the deployed API (Q5)
  - GitHub Packages enabled on the public repo, with the GHCR package set to public (Q1)
- **Docs this feature writes to:** ADR-0023 (measurements, decision, revised health timeout), ADR-0022 (revised to "`linux/amd64` image build and container smoke test; `arm64` added with an Oracle switch", Q7), `README.md`, `.env.example`, `docs/04-resume-map.md` (M0b rows).

## User stories

- As the author, I want to measure the memory of the real dependency set on the real host, so that I choose Render or Oracle from evidence instead of third-party claims.
- As the author, I want the image built and smoke-tested in CI under the host's memory limit, so that I never need Docker Desktop on a 16 GB laptop and a broken or oversized image never reaches Render.
- As the author, I want the skeleton API live on a public URL with a working health check, so that later milestones deploy onto a pipeline that already works.
- As an interviewer reading the repo, I want a committed table of RSS, cold start and image size with a stated decision rule, so that I can see the host choice was measured.

## Requirements

**Platform facts**

- **R1** The confirmed Render free-instance limits shall be recorded in ADR-0023 with the source URL and the date checked. The RAM and CPU figures (512 MB, 0.1 CPU) shall be cited from where they are actually stated: the instance-type table on Render's pricing page ([pricing](https://render.com/pricing)) and/or the instance type shown for the free service in the Render dashboard. The free-tier docs page ([free docs](https://render.com/docs/free)) does not state RAM or CPU, so it is cited only for the behaviour it does describe: spin-down after 15 minutes idle, about one minute to spin up, and 750 instance-hours a month. If the pricing page and the dashboard disagree, the dashboard value is used and the difference is noted. The ~90% switch threshold shall be stated in MiB, computed from the confirmed limit.

**Dependencies**

- **R2** The project's runtime dependencies shall include the real dependency set:
  - `langgraph`, `langchain-core` and `langgraph-checkpoint-postgres`
  - `presidio-analyzer` and `presidio-anonymizer`
  - `spacy` and the `en_core_web_sm` model, pinned reproducibly
  - `fastembed`
  - the LLM provider packages `langchain-groq` and `langchain-google-genai` (Q4)

  They are added with `uv add` and locked in `uv.lock`.
- **R3** Before a dependency is added, the build shall confirm it resolves to cp313 (or pure-Python) wheels for `win_amd64`, `linux/amd64` and `linux/arm64`, and record the result. If any dependency lacks a wheel, the spec author shall be told before going further (CLAUDE.md rule, ADR-0001).

**Models**

- **R4** `scripts/download_models.sh` (bash) shall download `BAAI/bge-small-en-v1.5` and `Xenova/ms-marco-MiniLM-L-6-v2` into a target directory. The directory is `.models/` by default and can be overridden by `MODELS_DIR`. When the models are already present, a re-run shall finish without downloading them again. Both models are listed by fastembed as supported: 0.067 GB and 0.08 GB ([fastembed supported models](https://qdrant.github.io/fastembed/examples/Supported_Models/)).
- **R5** The application shall load models only from the configured `models_dir`, passed explicitly to fastembed as `cache_dir`. In the image, the models shall be downloaded during the image build, so a running container never fetches a model.

**Spike**

- **R6** When `SPIKE_ENABLED=true`, the system shall initialise the real dependency set once at startup, in the FastAPI lifespan. It shall do all of the following:
  - compile a trivial LangGraph `StateGraph`
  - construct an `AsyncPostgresSaver` on a live connection to `DATABASE_URL`, without calling `setup()`
  - build a Presidio `AnalyzerEngine` configured explicitly for `en_core_web_sm`
  - build a fastembed `TextEmbedding` for bge-small
  - build a fastembed `TextCrossEncoder` for MiniLM-L6, only when `RERANKER_ENABLED=true`
  - construct a `ChatGroq` and a `ChatGoogleGenerativeAI` client object with a placeholder key, making no API call (Q4)

  onnxruntime threads shall be capped by an `ONNX_THREADS` setting, default 4 (ADR-0009).
- **R7** After initialising, the spike shall run each of these operations exactly once on fixed synthetic input, which contains no real personal data:
  - one embed
  - one rerank (only if enabled)
  - one Presidio analyse
  - one database round trip (`SELECT 1`)

  For each step it shall record a status (`ok`, `error` or `skipped`) and the duration in milliseconds.
- **R8** The spike shall record memory in MiB:
  - RSS after imports
  - RSS after the models load
  - steady RSS, sampled after the workload plus a fixed settle delay
  - peak RSS (the process high-water mark)
  - the cgroup memory current and peak values, if the platform exposes them

  The values are read with the standard library only, from Linux `/proc/self/status` (`VmRSS`, `VmHWM`) and the cgroup v2 `memory.current` / `memory.peak` files; no `psutil` (Q10). Any value the platform can't provide (including all of them on Windows) shall be `null`, not an error. The spike shall also record the time from the start of the lifespan to "ready" (`app_init_seconds`).
- **R9** When `GET /spike` is called with the spike enabled, the system shall return the report cached at startup. The report includes:
  - the reranker flag
  - the per-step statuses and durations
  - the memory values
  - `app_init_seconds`
  - the image's git SHA, if provided at build time

  The endpoint shall never run a model or a query per request.
- **R10** When `SPIKE_ENABLED` is false (the default), the system shall not import fastembed, spaCy, Presidio or LangGraph, and `GET /spike` shall return 404.
- **R11** If a spike step raises an exception, the system shall:
  - record that step as `error`, with the exception class name only
  - log the full details on the server
  - keep serving: `GET /health` still returns 200

  Exception messages, connection strings and stack traces shall never appear in the response.
- **R12** The new settings (`SPIKE_ENABLED`, `RERANKER_ENABLED`, `MODELS_DIR`, `ONNX_THREADS`) shall be typed fields in `Settings` and documented in `.env.example`, each with a comment.

**Container image**

- **R13** One `Dockerfile` shall build a `linux/amd64` image (ADR-0023; Render requires amd64, per [Render: deploying an image](https://render.com/docs/deploying-an-image)). The image shall:
  - use a Python 3.13 base
  - install dependencies from `uv.lock` with `--locked` and without the dev or eval groups
  - bake in the models through `scripts/download_models.sh`
  - run as a non-root user
  - start a single uvicorn process (no `--reload`, one worker) bound to `0.0.0.0:${PORT}`, defaulting to 10000, Render's default ([Render: web services](https://render.com/docs/web-services))
- **R14** A `.dockerignore` shall keep these out of the build context: `.env*` (except `.env.example`), `venv/`, `.venv/`, `.models/`, `node_modules/`, `frontend/`, `docs/learning/` and the cache directories.

**CI**

- **R15** On every pull request and every push to `main`, a CI job shall (amended 2026-12-17):
  1. build the image with Docker Buildx, using a layer cache
  2. **gating smoke:** run the container with `--memory 2g`, `SPIKE_ENABLED=true`, `RERANKER_ENABLED=true`, `ONNX_THREADS=1`, `HF_HUB_OFFLINE=1`, and `DATABASE_URL` pointing at the CI Postgres service. 2g is a stand-in until the Oracle feature sets it to the VM's real memory limit.
  3. wait for `GET /health` to return 200 with `"db": "ok"`
  4. assert that every `GET /spike` step that isn't skipped is `ok`
  5. assert that Docker reports the container was not OOM-killed
  6. **report-only smokes:** run the container twice more with `--memory` set to the confirmed Render limit (512 MiB) and `ONNX_THREADS=1`, once with `RERANKER_ENABLED=true` and once with `false`. Each writes its RSS row, or a row saying `OOM-killed`, to the job summary, and doesn't fail the job.
  7. write the RSS rows of all three runs and the uncompressed image size to the GitHub job summary
- **R16** The CI job shall fail on any of these (amended 2026-12-17):
  - a build error
  - in the **gating** smoke: `/health` not reaching 200 within a fixed timeout, a spike step in `error`, or an OOM kill

  The 512 MiB smokes are report-only. An OOM kill, a step error or crossing the ~90% RSS threshold there is recorded in the job summary, with an OOM kill shown explicitly as `OOM-killed`, and doesn't fail the job. The trigger has already fired (ADR-0023), so those runs now track the Render-limit numbers rather than gate (Q6).
- **R17** Existing unit and integration tests shall not download models or need the heavy dependencies initialised. Spike-off behaviour is tested in the normal `pytest` run; the real model run happens only in the container job.

**Deploy**

- **R18** After CI passes on `main`, the tested image shall be deployed to a Render free web service, as follows (Q1): a GitHub Actions job pushes the image to GHCR as a **public** package tagged with the commit SHA and `latest`, then calls the Render deploy hook with `imgURL` pinned to the SHA tag. Render runs the exact image CI tested and needs no registry credential. Deploys shall be identified by the commit SHA. Before building, the author checks in the Render dashboard that a free instance can run an image-backed service. **Fallback:** if it can't, the service is switched to Render building from the committed `Dockerfile` (Q1 option b). The CI image job (R15) still builds and smoke-tests the image, but the GHCR push and deploy-hook step are dropped, `render.yaml` uses the Docker runtime instead of the image runtime, and the deployed image is no longer byte-identical to the tested one. The switch is noted in ADR-0023.
- **R19** The Render service shall have:
  - plan `free`
  - health check path `/health`
  - `APP_ENV=production`
  - `DATABASE_URL` set as a secret in Render, never committed
  - `CORS_ORIGINS`
  - `SPIKE_ENABLED` and `RERANKER_ENABLED`. They are set in the dashboard to `SPIKE_ENABLED=false` (the skeleton runs with the spike off) and `RERANKER_ENABLED=false`, because the reranker-on spike was OOM-killed at 512 MiB in CI (amended 2026-12-17).

  This is defined in a committed `render.yaml` Blueprint (image runtime, `plan: free`, `healthCheckPath: /health`, secrets declared with `sync: false` so their values never enter the repo) (Q3). `DATABASE_URL` points at the Neon `prod` branch, never `dev` or `test` (Q5). Health checks must answer with 2xx/3xx within 5 seconds. After 60 seconds of failing checks, Render restarts the instance ([Render: health checks](https://render.com/docs/health-checks)).
- **R20** The repo shall not contain or print any secret: the Render deploy hook URL, the Neon URL or a registry token. Secrets live in GitHub Actions secrets and Render environment variables.

**Measurement scripts**

- **R21** `scripts/measure_rss.sh <base-url>` (bash, curl) shall:
  1. wait for `/health`
  2. fetch `/spike`
  3. print one table row with the reranker flag, the RSS values (after imports, after models, steady, peak), cgroup peak, steady and peak as a % of the limit, and PASS or FAIL against the ~90% trigger

  The same script shall work against a local server, the CI container and Render. Render free instances have no shell or SSH ([Render: SSH](https://render.com/docs/ssh)), so memory can only be read through HTTP.
- **R22** `scripts/measure_cold_start.sh <base-url>` (bash, curl) shall time one cold start: from the first request until the first `GET /health` that returns 200 with `"status": "ok"`. It prints the seconds and the UTC time. The author runs it by hand from the laptop at least 3 times, each after at least 16 minutes with no traffic, and records the median, minimum and maximum, alongside `app_init_seconds` from `/spike` to separate Render's wake-up from the app's own startup (Q8). No scheduled probe. On Render these runs use `SPIKE_ENABLED=true` and `RERANKER_ENABLED=false` only (amended 2026-12-17). If the Render spike-on run is OOM-killed or crash-loops, the author records that as the result and sets `SPIKE_ENABLED=false` at once.

**Health timeout**

- **R25** `GET /health` shall always answer within Render's 5-second health-check timeout: the DB ping uses a 3-second connect timeout and a 4-second overall bound (Q9). When the DB check times out or fails, `/health` still returns **HTTP 200**, with the DB status in the body (`"db"` set to a value other than `ok`, e.g. `"error"`). It never returns 5xx for a DB problem, so Render's health check never restarts the service just because Neon is waking. ADR-0023's health-check contract shall be revised to these values.

**Results and docs**

- **R23** ADR-0023 shall gain a "Measurements (M0b)" section containing (amended 2026-12-17):
  - a table of CI rows, filled now: 512 MiB with the reranker on (OOM-killed) and off, and the 2g reranker-on run. Each row has per-step RSS, peak RSS, cgroup peak where available, % of 512 MiB, whether an OOM kill happened, `ONNX_THREADS`, the date and the run's SHA
  - a Render row with the reranker off, filled after merge (T25), and a Render reranker-on row that says "not run: OOM-killed in CI at 512 MiB"
  - the cold start as the median of at least 3 runs, with the minimum and maximum
  - `app_init_seconds`
  - the image size, both uncompressed (CI) and compressed (registry or Render)
  - the date and the commit SHA
  - the decision, made by applying the trigger rule exactly as worded: RSS > ~90% of the confirmed limit with the reranker on, or any OOM kill, means planning Oracle and adding an `arm64` build. Outcome (2026-12-17): the trigger fired, so the decision is "Oracle planned before M2". The host switch itself is recorded by a new ADR that supersedes ADR-0023's host decision (`docs/adr/README.md`), written by the Oracle feature.
- **R24** The README shall document the deploy pipeline and the new bash commands. `docs/04-resume-map.md` shall point its M0b rows at the real file paths.

## Acceptance criteria

- [ ] **AC1** (R1) `grep -n "512" docs/adr/0023-deployment-render-oracle.md` shows the confirmed limit next to its source (the render.com/pricing URL and/or "Render dashboard, instance type") and a check date, and the threshold is stated in MiB. The RAM/CPU figures are not attributed to render.com/docs/free.
- [ ] **AC2** (R2, R3) `export UV_PROJECT_ENVIRONMENT=venv && uv sync --locked` succeeds on Windows Git Bash and in CI.
  - For each of `x86_64-pc-windows-msvc`, `x86_64-manylinux_2_28` and `aarch64-manylinux_2_28`, `uv pip compile pyproject.toml --python-version 3.13 --python-platform <platform> --only-binary :all:` resolves without error.
  - With `--python-platform`, uv selects wheels for the target platform ([uv CLI reference](https://docs.astral.sh/uv/reference/cli/)). The design fixes the exact command, including how the `en_core_web_sm` URL source is handled.
- [ ] **AC3** (R4) Given an empty `MODELS_DIR`, `bash scripts/download_models.sh` exits 0 and both model directories exist. A second run exits 0 without network downloads: it logs that it's skipping, or it passes with networking disabled.
- [ ] **AC4** (R5, R13) In CI, the container started with `HF_HUB_OFFLINE=1` (and no model volume) reaches `/spike` with the embed and rerank steps `ok`.
- [ ] **AC5** (R6, R7, R9) In CI, with `RERANKER_ENABLED=true`, `GET /spike` returns 200. All four steps are `ok`, and each has a duration.
- [ ] **AC6** (R6, R7) In CI, with `RERANKER_ENABLED=false`, the rerank step is `skipped`, the other three are `ok`, and the report shows the reranker flag as false.
- [ ] **AC7** (R8) In CI, the `/spike` report has numeric `rss_after_imports_mib`, `rss_after_models_mib`, `rss_steady_mib` and `rss_peak_mib`, a numeric `app_init_seconds`, and cgroup fields that are either numeric or `null`. The field names are final in the design.
- [ ] **AC8** (R9) A unit test with a fake spike report shows that calling `GET /spike` twice doesn't call the model or DB functions again: the call count stays at 1.
- [ ] **AC9** (R10) A unit test shows that with `SPIKE_ENABLED` unset, `GET /spike` returns 404. After `create_app()`, `fastembed`, `spacy`, `presidio_analyzer` and `langgraph` are not in `sys.modules`.
- [ ] **AC10** (R11) A unit test makes one spike step raise an exception whose message contains a fake DSN. The test checks that:
  - that step is reported as `error` with the class name only
  - the response body doesn't contain the DSN text
  - `GET /health` still returns 200
- [ ] **AC11** (R12) A unit test checks that `Settings` parses the four new variables and their defaults (`SPIKE_ENABLED=false`, `RERANKER_ENABLED=true`, `ONNX_THREADS=4`), and `grep` finds each of them in `.env.example`.
- [ ] **AC12** (R13) In CI:
  - `docker image inspect` reports `Os=linux` and `Architecture=amd64`
  - `docker run --rm <image> id -u` prints a UID other than 0
  - the container serves `/health` on the port given in `PORT`
- [ ] **AC13** (R14, R20) In CI, `docker run --rm <image> sh -c 'test ! -e .env && test ! -d venv && test ! -d frontend'` exits 0. Searching the repo for `api.render.com/deploy` and `neon.tech` finds only placeholders.
- [ ] **AC14** (R15, R16; amended 2026-12-17) The CI image job is green on the feature PR. Its job summary shows the 2g gating row, both 512 MiB report-only rows (each with numbers or `OOM-killed`) and the image size. `docker inspect -f '{{.State.OOMKilled}}'` printed `false` for the 2g gating run.
- [ ] **AC15** (R17) `venv/Scripts/python -m pytest -m "not integration"` passes on a machine without `.models/` and without network access to Hugging Face.
- [ ] **AC16** (R18, R19) After merging to `main`:
  - `curl -s https://<service>.onrender.com/health` returns 200 with `"status":"ok"` and `"db":"ok"`
  - with the spike flag on and `RERANKER_ENABLED=false`, `GET /spike` reports the commit SHA of the merged commit (amended 2026-12-17). If that spike-on run is OOM-killed or crash-loops, this check is recorded as not met, with the reason, and `SPIKE_ENABLED` is set back to `false` at once.
- [ ] **AC17** (R21) `bash scripts/measure_rss.sh http://localhost:8000` (local, spike on) and `bash scripts/measure_rss.sh https://<service>.onrender.com` each print one well-formed table row and exit 0. The Render row (reranker off, amended 2026-12-17) has a PASS or FAIL verdict based on peak RSS, or is recorded as OOM-killed; the local Windows row, where memory values are `null` (R8), shows `n/a` and the verdict `N/A` (design Q3).
- [ ] **AC18** (R22) `bash scripts/measure_cold_start.sh https://<service>.onrender.com`, run after at least 15 minutes of idle time with `SPIKE_ENABLED=true` and `RERANKER_ENABLED=false` (amended 2026-12-17), prints a duration in seconds and exits 0.
- [ ] **AC19** (R23) ADR-0023 contains:
  - the "Measurements (M0b)" table, with the three CI rows (amended 2026-12-17), the Render reranker-off row, and the Render reranker-on row marked "not run: OOM-killed in CI"
  - a cold-start median from at least 3 runs
  - both image sizes
  - a date and a SHA
  - a decision sentence that quotes the trigger and states the outcome: "Oracle planned before M2" (amended 2026-12-17)
- [ ] **AC20** (R24) The README has a deploy section listing `download_models.sh`, `measure_rss.sh` and `measure_cold_start.sh`, and `docs/04-resume-map.md` no longer shows `…` placeholders for M0b.
- [ ] **AC21** (R25) A unit test with a DB ping that hangs shows `GET /health` returns 200, with `db` not `ok`, in under 5 seconds. `grep` finds the 3 s / 4 s values in ADR-0023.
- [ ] **AC22** (Q7) `docs/adr/0022-*.md` no longer says "multi-arch Docker build check" and states the `linux/amd64` build and smoke test.
- [ ] **AC23** (R19) `render.yaml` exists, declares `plan: free` and `healthCheckPath: /health`, and every secret in it uses `sync: false` with no value.
- [ ] **AC24** (R8, R23) `app_init_seconds` measured on Render (from `/spike` with the spike on and the reranker off, amended 2026-12-17) is recorded in ADR-0023, and it is well under Render's 15-minute deploy window (a deploy whose service doesn't become healthy in that window fails). ADR-0023 notes that `app_init_seconds` is also paid on every cold start, on top of Render's wake-up time, so it is part of the cold-start figure in R22.

## Security, privacy and isolation

- **No tenant data and no auth yet.** The spike touches no tenant tables. Its only database operation is `SELECT 1`, and it never calls `AsyncPostgresSaver.setup()`. So it creates no schema and no rows, and ADR-0011's checkpoint-ownership rule isn't triggered: no graph state is read or resumed.
- **`/spike` is public on Render if enabled.** To limit abuse:
  - it only returns a cached report and does no per-request work (R9)
  - it's off by default (R10)
  - it returns no exception messages, DSNs, environment values or paths beyond the model ids (R11)

  It ships in the production image but stays off (`SPIKE_ENABLED=false`) except while measuring, then is turned off again; the module is removed when M2/M3 bring the real embedder and reranker, or at M9 at the latest (Q2).
- **Synthetic input only.** The Presidio and embedding inputs are fixed strings with made-up names, emails and order IDs. No real personal data is used or logged.
- **Secrets:**
  - `DATABASE_URL` lives only in Render env vars and local `.env`
  - the deploy hook URL and any registry token live only in GitHub Actions secrets
  - the image contains no `.env` (R14, AC13)
  - CI never echoes secrets, and the job summary prints only memory numbers and the image size
- **Least privilege:** the container runs as a non-root user (R13). The CI job that pushes to the registry asks only for `packages: write` on that job, and the default workflow permission stays `contents: read`.
- **Database for the deployed API:** it must not be the `test` branch, which integration tests migrate down and up. It uses a new Neon `prod` branch, separate from `dev` and `test` (Q5).
- **`/health` contract:** it always returns 200, and the error details stay in the server logs. Its DB ping is bounded at 3 s connect / 4 s overall so it fits Render's 5-second check (R25, Q9).

## Out of scope

- Any product feature: auth, tenants, RLS tables, ingestion, retrieval, the chat graph or guardrail logic. The spike only imports and initialises the libraries; the real `Embedder`, reranker and PII modules arrive in M2, M3 and M6.
- The `linux/arm64` image and any Oracle setup. Those are added only if the trigger fires, as a follow-up feature.
- The SPA on Cloudflare Pages, cross-site cookies, CSRF, the waking-up banner and demo limits (M9).
- Production-grade observability, Langfuse, and alerting.
- Running Alembic migrations against the deployed database. There are no tables to migrate yet.
- Optimising memory beyond the reranker flag, such as model quantisation, swapping spaCy for regex, or allocator tuning. If the numbers fail, that's a decision for a follow-up.
- Building images locally or using Docker Desktop.

## Constraints

- **Free only.**
  - Render free web service: 512 MB, 0.1 CPU ([pricing](https://render.com/pricing), confirmed in the dashboard, R1); sleeps after 15 minutes idle, 750 h a month ([render.com/docs/free](https://render.com/docs/free)). Free builds draw on a limited monthly pipeline allowance, which is one reason the image is built in CI (Q1).
  - GitHub Actions is free on a public repo (ADR-0022).
  - GHCR storage and bandwidth are free for public packages ([GitHub Packages billing](https://docs.github.com/en/billing/managing-billing-for-your-products/managing-billing-for-github-packages/about-billing-for-github-packages)).
- **No local Docker.** Images are built only in GitHub Actions or by Render (ADR-0023, CLAUDE.md, architecture §7).
- **Python 3.13 + uv.** Use `UV_PROJECT_ENVIRONMENT=venv` locally and `uv sync --locked`. Check cp313 wheels for `win_amd64`, `linux/amd64` and `linux/arm64` before adding a dependency (ADR-0001).
- **Image platform:** `linux/amd64` only (ADR-0023 as revised). ADR-0022 is revised to match (Q7); `arm64` is added only with an Oracle switch.
- **Bash only:** every script and command is bash-compatible and runs in Git Bash on Windows, with forward slashes and LF endings.
- **CPU-only models:** fastembed with ONNX, onnxruntime threads capped (ADR-0009), MiniLM-L6 behind `RERANKER_ENABLED` (ADR-0010), and `en_core_web_sm` configured explicitly rather than Presidio's default large model (ADR-0016).
- **Windows event loop:** a local spike run must use the `selector_loop` flag (CLAUDE.md commands). On Linux, the container uses the default loop.
- **Health check contract:** `/health` always returns 200 and reports `db` (ADR-0023). Render's check times out at 5 seconds, so the DB ping is bounded at 4 seconds (R25).
- **Laptop RAM:** a local spike run is optional and is one process. Running all the models on the 16 GB laptop is fine, but no extra services should run alongside it.

## Open questions

- **Q1** Decided: GitHub Actions builds the image and pushes it to GHCR as a public package tagged with the SHA and `latest`. A Render deploy hook then runs it with `imgURL` pinned to the SHA (R18). Fallback: if the free plan can't run an image-backed service, use option (b), Render building from the `Dockerfile`. CI still builds and tests the image.
- **Q2** Decided: it ships, gated by `SPIKE_ENABLED` (default false). It's on only while measuring, and is removed with M2/M3 or at M9 at the latest.
- **Q3** Decided: a committed `render.yaml` Blueprint (R19, AC23).
- **Q4** Decided: yes. `langchain-groq` and `langchain-google-genai` are imported and their clients constructed, with no API call (R2, R6).
- **Q5** Decided: a new Neon `prod` branch, separate from `dev` and `test` (R19).
- **Q6** Decided: report only. CI fails on an OOM kill or a step error, not on the RSS threshold (R16). Amended 2026-12-17: the gate is the 2g reranker-on run; the 512 MiB runs are report-only.
- **Q7** Decided: ADR-0022 is revised to "`linux/amd64` image build and container smoke test; `arm64` added with an Oracle switch" (AC22).
- **Q8** Decided: run by hand at least 3 times, each after at least 16 minutes idle, recording the median, min and max plus `app_init_seconds` (R22).
- **Q9** Decided: the DB ping is bounded at 3 s connect and 4 s overall. On a DB timeout or failure, `/health` returns HTTP 200 with the DB status in the body (`db` not `ok`), never 5xx, so Render's health check doesn't restart the service while Neon wakes. ADR-0023 is revised to match (R25, AC21).
- **Q10** Decided: the standard library plus `/proc` and cgroup files, with no `psutil` (R8).
