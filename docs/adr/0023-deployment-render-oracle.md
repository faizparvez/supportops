# ADR-0023: Render free as primary host, Oracle Always Free VM as fallback

- **Status:** Accepted (chosen by the author)
- **Date:** 2026-11-28
- **Revised:** 2026-11-28 (verification review: Render's 512 MB marked unconfirmed; it becomes a pre-milestone check)
- **Revised:** 2026-11-28 (plan 02: image is `linux/amd64` only for now and is built in GitHub Actions or on Render, never locally; `arm64` is added only if we switch to Oracle. The memory spike, milestone M0b, loads the real dependency set with the reranker on and off.)
- **Revised:** 2026-12-13 (M0a: `GET /health` always returns 200 and reports the database in a separate `db` field. See "Health check contract" below.)
- **Revised:** 2026-12-15 (M0b: free-instance limits confirmed in the Render dashboard; the trigger is defined as peak RSS against 460.8 MiB; the deploy pipeline is GHCR plus a deploy hook; health timeouts tightened to 3 s connect / 4 s overall.)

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

1. On every PR and push, the CI `image` job builds the `linux/amd64` image with Buildx and smoke-tests it under `--memory 512m --memory-swap 512m` (no swap), reranker on and off (ADR-0022).
2. On `main` only, it pushes the tested image to GHCR as `ghcr.io/<owner>/supportops:<sha>`.
3. When `backend`, `frontend` and `image` have all passed, the `deploy` job retags that same manifest as `:latest` (`docker buildx imagetools create`, no rebuild) and calls Render's deploy hook with `imgURL` set to the SHA tag (secret `RENDER_DEPLOY_HOOK_URL`).
4. Render pulls the public GHCR package (`render.yaml`, image runtime, `plan: free`, `healthCheckPath: /health`).

So the deployed image is byte-identical to the one smoke-tested under the memory cap. **Fallback** (if free stops allowing image-backed services): `runtime: docker` with `dockerfilePath: ./Dockerfile` in `render.yaml`, drop the GHCR push and the `deploy` job, and Render builds from the Dockerfile instead.

### Measurements (M0b)

Filled in after the first Render deploy (post-merge; spec 01, task T25): four RSS rows (Render and CI, reranker on and off) each with its `ONNX_THREADS`, cold-start median/min/max (taken with `SPIKE_ENABLED=true`, so they include model loading), Render `app_init_seconds` (paid on every cold start while the spike is on), compressed and uncompressed image sizes, date, SHA, each flag toggle, and the decision.

_Pending._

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
