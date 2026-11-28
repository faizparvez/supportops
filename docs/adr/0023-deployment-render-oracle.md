# ADR-0023: Render free as primary host, Oracle Always Free VM as fallback

- **Status:** Accepted (chosen by the author)
- **Date:** 2026-11-28
- **Revised:** 2026-11-28 (verification review: Render's 512 MB marked unconfirmed; it becomes a pre-milestone check)
- **Revised:** 2026-11-28 (plan 02: image is `linux/amd64` only for now and is built in GitHub Actions or on Render, never locally; `arm64` is added only if we switch to Oracle. The memory spike, milestone M0b, loads the real dependency set with the reranker on and off.)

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
   - **512 MB RAM according to third-party reports, unconfirmed.** Must be checked on Render's own pricing page or dashboard before the memory test.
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
- **Before the first milestone,** confirm Render's actual free-instance RAM on Render's own pricing page or dashboard.
- **The switch trigger,** measured in milestone M0b (memory spike): resident memory above ~90% of the confirmed limit (≈450 MB if the limit is 512 MB) with the reranker on, or any out-of-memory kill.
- **The spike loads the real dependency set:** LangGraph + LangChain (with the Postgres checkpointer), Presidio + spaCy `en_core_web_sm`, the fastembed embedder (bge-small) and reranker (MiniLM-L6), and SQLAlchemy + psycopg with a live Neon connection. It runs one embed, one rerank, one Presidio analysis and one DB round trip, and records peak and steady RSS **with the reranker on and off**, plus cold-start time.
- **Image:** one Dockerfile with models baked in, built for **`linux/amd64` only for now**. It is built in **GitHub Actions (pushed to GHCR) or by Render's builder, never on the laptop**, because Docker Desktop is too heavy for 16 GB. If the trigger fires and we switch to Oracle, a `linux/arm64` build is added then. Hosts can still be switched without code changes.
- **Everything else:**
  - SPA on **Cloudflare Pages**
  - database on **Neon** (ADR-0004)
  - traces on **Langfuse Cloud** (ADR-0019)
  - optionally, the image on GitHub Container Registry
- **Cold start:** the SPA shows a "waking up the demo" banner while the API health check is pending.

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
