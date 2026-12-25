# ADR-0023: Render free as primary host, Oracle Always Free VM as fallback

- **Status:** Accepted (chosen by the author)
- **Status (2026-12-25):** Host decision superseded by [ADR-0025](0025-azure-vm-host.md) (Azure VM, `amd64`, deployed by SHA over SSH). Render and the Oracle fallback are no longer the plan; the health check contract, the image rules and the measurements below still apply. The text below is not rewritten.
- **Date:** 2026-11-28
- **Revised:** 2026-11-28 (verification review: Render's 512 MB marked unconfirmed; it becomes a pre-milestone check)
- **Revised:** 2026-11-28 (plan 02: image is `linux/amd64` only for now and is built in GitHub Actions or on Render, never locally; `arm64` is added only if we switch to Oracle. The memory spike, milestone M0b, loads the real dependency set with the reranker on and off.)
- **Revised:** 2026-12-13 (M0a: `GET /health` always returns 200 and reports the database in a separate `db` field. See "Health check contract" below.)
- **Revised:** 2026-12-17 (M0b: CI measurements recorded; the switch trigger fired; Oracle planned before M2. The host switch itself will be a new ADR superseding this one's host decision.)
- **Revised:** 2026-12-15 (M0b: free-instance limits confirmed in the Render dashboard; the trigger is defined as peak RSS against 460.8 MiB; the deploy pipeline is GHCR plus a deploy hook; health timeouts tightened to 3 s connect / 4 s overall.)
- **Revised:** 2026-12-20 (M1: ADR-0024 makes the SPA same-origin, served by FastAPI at launch, so the Cloudflare Pages lines below no longer apply.)
- **Revised:** 2026-12-21 (M2, spec 03: no Render service was ever created, since the deploy hook secret was never set, so nothing is hosted yet and the lines below that describe Render as running are plans, not facts. The Oracle migration is reordered to come **after** M2, so the VM is sized for the real worker and embedding workload. The host decision here is unchanged, and the earlier text is not rewritten.)

## Context

The public demo must cost nothing. It needs:

- one-click login
- strict limits
- no visitor uploads
- mock refunds

The backend loads two small ONNX models and a spaCy model, which makes memory the main hosting risk. The author has a GitHub Student Pack and an Oracle Cloud Always Free account (card used for verification only).

## Options considered

1. **Render free web service.**
   - Docker deploy, no card.
   - **512 MB RAM and 0.1 CPU, confirmed** (source: Render dashboard, instance type, checked 2026-12-15). See "Confirmed limits" below.
   - Sleeps after 15 minutes idle with about a minute to wake, and 750 instance-hours a month (also third-party figures).
   - No persistent disk, which is fine because all state is in Neon.
2. **Oracle Cloud Always Free ARM VM.**
   - Up to 24 GB RAM and always on.
   - More operations work: Docker, TLS via Caddy, OS updates, firewall.

Also evaluated and not chosen:

- **Hugging Face Spaces (free CPU Basic, 2 vCPU / 16 GB).** The official docs say Gradio and Docker Spaces on free hardware now require PRO ($9 a month), so it isn't free for a backend.
- **Azure for Students (GitHub Student Pack: $100 for 12 months)** + Azure Container Apps' free grant (180k vCPU-s, 360k GiB-s, 2M requests a month). It would give 1-2 GiB with scale-to-zero, but the author chose Render plus Oracle.
- **Heroku (Student Pack: $13 a month for 24 months).** Only 512 MB, so it's no better than Render.
- **DigitalOcean.** The student credit ended after July 31, 2026.

## Decision

- **Primary:** Render free web service running the FastAPI backend. The job worker runs in-process (ADR-0006).
- **Fallback:** the Oracle Always Free ARM VM.
- **Confirmed limits:** see the section below (checked 2026-12-15, before M0b).
- **The switch trigger,** measured in milestone M0b (memory spike): **peak RSS** (`VmHWM`, the process high-water mark) **with the reranker on** above 90% of the limit, i.e. 512 MiB × 0.90 = **460.8 MiB**, or any out-of-memory kill. Peak, not steady, because an OOM kill happens at the peak. Steady RSS and the cgroup values are reported but don't decide.
- **The spike loads the real dependency set:** LangGraph + LangChain (with the Postgres checkpointer), Presidio + spaCy `en_core_web_sm`, the fastembed embedder (bge-small) and reranker (MiniLM-L6), and SQLAlchemy + psycopg with a live Neon connection. It runs one embed, one rerank, one Presidio analysis and one DB round trip, and records peak and steady RSS **with the reranker on and off**, plus cold-start time.
- **Image:** one Dockerfile with models baked in, built for **`linux/amd64` only for now**. It is built in **GitHub Actions, never on the laptop**, because Docker Desktop is too heavy for 16 GB. If the trigger fires and we switch to Oracle, a `linux/arm64` build is added then. Hosts can still be switched without code changes.
- **Deploy pipeline (M0b):** see "Deploy pipeline" below. Render runs the exact image CI tested; it never builds.
- **Everything else:**
  - SPA on **Cloudflare Pages**
  - database on **Neon** (ADR-0004)
  - traces on **Langfuse Cloud** (ADR-0019)
  - optionally, the image on GitHub Container Registry
- **Cold start:** the SPA shows a "waking up the demo" banner while the API health check is pending.

### Health check contract (revised 2026-12-13)

Render's health check path is `GET /health` (`backend/src/supportops/api/health.py`). It **always returns HTTP 200** while the process is up. The body reports the database separately:

```json
{"status": "ok", "db": "ok" | "error" | "not_configured"}
```

Why the database doesn't decide the status code:

- **Render restarts on failed health checks.** If `/health` returned 503 whenever the database was unreachable, a database problem would make Render restart an API process that is working fine. Restarting can't fix a database outage. It only adds a cold start on top.
- **Neon wakes up slowly.** Neon suspends the compute after 5 minutes idle (ADR-0004). The first query after that waits for it to wake. A health probe that lands during a wake-up shouldn't count as the API being down.
- **The probe must always answer, within Render's 5 s check.** The DB ping is bounded by libpq `connect_timeout=3` (3 s connect, `CONNECT_TIMEOUT_SECONDS` in `db/engine.py`) and `asyncio.timeout(4)` (4 s overall, `PING_TIMEOUT_SECONDS` in `api/health.py`). M0a used 5 s / 6 s, which could exceed Render's 5 s health-check timeout while Neon wakes; M0b tightened them (revised 2026-12-15, tested by `test_health_answers_within_5s_when_db_hangs`). Without any bound, an unreachable database hung the endpoint indefinitely on Windows, which would also have looked like a dead process to Render.
- **Callers still see the DB state.** The SPA's wake-up banner and CI read the `db` field. Error details are logged on the server, never returned in the response.

Tradeoff: an instance with a permanently broken `DATABASE_URL` stays "healthy" to Render. That's acceptable for a single-instance demo; the `db` field and the logs show it. If we ever need traffic routing by DB state, add a separate readiness path rather than changing `/health`.

### Confirmed limits (revised 2026-12-15)

| Limit | Value | Source | Checked |
|---|---|---|---|
| Free instance RAM | 512 MB, read as **512 MiB** (matches Docker's `--memory 512m`) | Render dashboard, instance type (New Web Service → Existing Image → Compute) | 2026-12-15 |
| Free instance CPU | 0.1 | Render dashboard, instance type | 2026-12-15 |
| Image-backed services on free | allowed | Render dashboard | 2026-12-15 |
| Trigger threshold | 90% × 512 MiB = **460.8 MiB** peak RSS, reranker on | this ADR | 2026-12-15 |

The MiB reading is checked against `cgroup_limit_mib` (cgroup v2 `memory.max`) read inside the Render container by the spike; any difference is noted under "Measurements (M0b)".

### Deploy pipeline (revised 2026-12-15)

1. On every PR and push, the CI `image` job builds the `linux/amd64` image with Buildx and smoke-tests it with no swap: a 2g gating smoke (reranker on) + 512m report-only smokes (reranker on and off) (ADR-0022).
2. On `main` only, it pushes the tested image to GHCR as `ghcr.io/<owner>/supportops:<sha>`.
3. When `backend`, `frontend` and `image` have all passed, the `deploy` job retags that same manifest as `:latest` (`docker buildx imagetools create`, no rebuild) and calls Render's deploy hook with `imgURL` set to the SHA tag (secret `RENDER_DEPLOY_HOOK_URL`).
4. Render pulls the public GHCR package (`render.yaml`, image runtime, `plan: free`, `healthCheckPath: /health`).

So the deployed image is byte-identical to the one smoke-tested under the memory cap. **Fallback** (if free stops allowing image-backed services): `runtime: docker` with `dockerfilePath: ./Dockerfile` in `render.yaml`, drop the GHCR push and the `deploy` job, and Render builds from the Dockerfile instead.

### Measurements (M0b)

**CI, run 49863118740, commit `5c0c358`, 2026-12-16.** `linux/amd64` image on a GitHub-hosted runner, `--memory` equal to `--memory-swap` (no swap), `ONNX_THREADS=1` (the `render.yaml` value), `SPIKE_ENABLED=true`, models baked in, `HF_HUB_OFFLINE=1`. RSS is `VmRSS` after each step, from the runner's `Spike step` log lines. All values are in MiB, and the % is of 512 MiB.

| Run | imports | graph | presidio | embedder | reranker | llm_clients | embed | rerank | presidio_analyze | db | Peak RSS | cgroup peak | % of 512 | OOM kill |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| CI 512m, reranker **on** | 251.5 | 251.5 | 306.0 | 475.6 | 576.1 | 577.8 | 579.4 | 579.9 | killed here | not reached | ≥ 579.9 | n/a | ≥ 113% | **yes**, about 6 s after start, before `/health` |
| CI 512m, reranker **off** | 251.5 (after imports) | | | 477.1 (after models) | skipped | | | skipped | | | 493.2 (steady 493.2) | 420.4 | 96.3% | no |
| CI 2g, reranker **on** | 251.4 | 251.4 | 305.8 | 476.1 | 574.4 | 576.0 | 577.7 | 578.1 | 588.6 | 592.0 | 592.0 | see run summary | 115.6% | no |

The reranker-off row comes from the report's fields (`rss_after_imports_mib`, `rss_after_models_mib`, steady and peak), because a passing run doesn't print its step log lines. The 2g steady and cgroup values are in that run's job summary. The uncompressed image size wasn't recorded in this run, because the size step was skipped after the smoke failure. It comes from the next run, below; the compressed size comes from the first `main` run (T25).

**CI, run 49881003901, commit `4b6deb9`, 2026-12-17** (green: the 2g gate passed and the 512m smokes are report-only). The same settings as above, and the values are the `/spike` report's fields:

| Run | After imports | After models | Steady RSS | Peak RSS | cgroup peak | % of 512 | `app_init_seconds` | OOM kill |
|---|---|---|---|---|---|---|---|---|
| CI 2g, reranker **on** (gate) | 251.8 | 572.3 | 588.2 | 588.2 | 515.0 | 114.9% | 2.5 | no |
| CI 512m, reranker **on** (report only) | | | | | | | | **yes**, before `/health` |
| CI 512m, reranker **off** (report only) | 251.3 | 476.8 | 493.1 | 493.1 | 420.1 | 96.3% | 2.41 | no |

Image size, uncompressed (`docker image inspect` `.Size`): **356.1 MiB**. The runner's `app_init_seconds` is on a multi-core machine; Render's 0.1 CPU will be slower (T25).

What the numbers show:

- **Where the memory goes.** Imports take about 250 MiB, Presidio with spaCy `en_core_web_sm` about 55 MiB, the bge-small embedder about 170 MiB, and the MiniLM-L6 reranker about 100 MiB. Even with the reranker off, the set sits at about 477 MiB after the models load.
- **`VmRSS` can exceed the cgroup limit without a kill.** In the 512m reranker-on run, `VmRSS` reached 579.9 MiB before the kill, and with the reranker off the cgroup peak (420.4) stayed below peak RSS (493.2). `VmRSS` also counts file-backed pages (shared libraries, memory-mapped model files), which the kernel can reclaim under the cgroup limit, so RSS overstates cgroup pressure. The kill came once `presidio_analyze` needed memory that couldn't be reclaimed. The trigger uses peak RSS on purpose, as the cautious reading.

**Render rows** (after merge, spec 01 T25; `ONNX_THREADS=1`):

| Run | Peak RSS | Steady RSS | cgroup peak | `cgroup_limit_mib` | % of 512 | OOM kill |
|---|---|---|---|---|---|---|
| Render, reranker **off** | _pending (T25)_ | | | | | |
| Render, reranker **on** | not run: OOM-killed in CI at 512 MiB | | | | | |

Cold start (median / min / max of at least 3 runs, with `SPIKE_ENABLED=true` and `RERANKER_ENABLED=false`, so model loading is included), Render `app_init_seconds` (paid on every cold start while the spike is on), image sizes and each flag toggle: _pending (T25)_. If the spike-on service is OOM-killed or crash-loops on Render, that is recorded here as the result, and `SPIKE_ENABLED` is set back to `false` at once.

**Decision (2026-12-17).** The trigger, as worded above, is "**peak RSS (`VmHWM`) with the reranker on above 90% of the limit, i.e. 512 MiB × 0.90 = 460.8 MiB, or any out-of-memory kill**". It fired: with the reranker on, the spike was OOM-killed at 512 MiB, and even with the reranker off, peak RSS was 493.2 MiB (96.3%). **Oracle planned before M2.** Render keeps hosting the skeleton (`SPIKE_ENABLED=false`, `RERANKER_ENABLED=false`) until then. Per `docs/adr/README.md`, the switch itself will be recorded by a new ADR that supersedes this ADR's host decision. That ADR is written by the Oracle migration feature, which also adds the `linux/arm64` build.

## Consequences and tradeoffs

- Render's sleep makes the first visit slow, which is acceptable for a portfolio demo.
- The Oracle fallback means owning server operations. It is documented in a runbook when it's needed.
- Render free bandwidth (reportedly reduced in 2026) is fine for a text chat.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Render free; Oracle Always Free; Cloudflare Pages; Neon; Langfuse Hobby. |
| CPU / Windows laptop | Nothing hosted locally. |
| Hiring signal | Containerised deploy with a measured fallback (multi-arch if we move to Oracle). |
| Explainable | A "primary + measured trigger + fallback" story. |

## Revisit when

Memory tests fail (switch to Oracle), Render changes its free tier, or the demo needs to be always on.

## Sources

- https://render.com/hosting/fastapi , https://flaviocopes.com/hosting-free-tiers.md , https://snapdeploy.dev/state-of-free-hosting
- https://huggingface.co/docs/hub/en/spaces-overview , https://discuss.huggingface.co/t/docker-sdk-now-marked-as-paid-when-creating-a-new-space/177580
- https://perkstack.co/blog/github-student-pack-guide , https://getstudentperks.com/guides/free-cloud-credits-for-students
- https://azure.microsoft.com/en-gb/pricing/details/container-apps/
