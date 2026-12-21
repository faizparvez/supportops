# ADR-0006: Postgres job table with a SKIP LOCKED worker

- **Status:** Accepted
- **Date:** 2026-11-28
- **Revised:** 2026-11-28 (verification review: added lease + heartbeat requeue for stuck jobs, and throttled injection scanning during ingestion)
- **Revised:** 2026-12-21 (M2, spec 03: the heartbeat is deferred. The lease is set once at claim (`JOB_LEASE_SECONDS`, default 300) and must outlast the largest allowed job, which the page and chunk caps bound. A worker that overruns it is harmless, because completion is fenced on `locked_by`. No injection scan and no 429 handling yet: no rate-limited API is called during ingestion until M6, which brings back the heartbeat if its scans need longer leases.)

## Context

Document ingestion runs in the background: parse, chunk, injection-scan, embed, then index. Each document shows a status: `queued`, `processing`, `indexed` or `failed`. Checkpoint pruning (ADR-0011) also needs a periodic job. Render free has no separate background-worker service, and Redis would be another service to run.

Workers can die mid-job (Render sleep, out-of-memory kill, redeploy), so a claimed job must never stay stuck in `processing`. The injection-scan step calls a rate-limited API (Groq Prompt Guard at 30 RPM, ADR-0015), so jobs can legitimately run for minutes.

## Options considered

1. **Own `jobs` table + worker loop.** The worker claims jobs with `SELECT … FOR UPDATE SKIP LOCKED` and holds a time-limited lease. About 150 lines of code.
2. **Procrastinate.** A mature Postgres-backed task library. Its PyPI page says it is looking for additional maintainers. (The Redis-based arq is maintenance-only.)

## Decision

Use **our own job table and worker**:

- Job states map one-to-one to document statuses.
- Locally, the worker runs as a separate command.
- In production, it runs as an asyncio task started in the FastAPI lifespan.
- It uses Neon's direct (unpooled) connection.
- It polls on an interval. LISTEN/NOTIFY is an optional optimisation, and it doesn't work through Neon's pooler.
- Each job sets `app.tenant_id` for its transactions (ADR-0013).

### Lease and heartbeat

**Columns:** `status`, `attempts`, `max_attempts`, `locked_by` (worker ID), `lease_expires_at`, `heartbeat_at`, `run_after`, `last_error`.

1. **Claim.** In one transaction: select the oldest `queued` job with `run_after <= now()` using `FOR UPDATE SKIP LOCKED LIMIT 1`. Then set `status='processing'`, `locked_by=<worker_id>`, `lease_expires_at=now()+lease` (e.g. 60 s) and `attempts=attempts+1`.
2. **Heartbeat.** While working, including while waiting on throttling or retry backoff, the worker extends the lease about every lease/3: `UPDATE jobs SET lease_expires_at=now()+lease, heartbeat_at=now() WHERE id=$1 AND locked_by=<worker_id> AND status='processing'`. If zero rows are updated, the worker has lost the lease, so it stops and discards its work.
3. **Reaper (each poll).** It finds jobs where `status='processing' AND lease_expires_at < now()`.
   - If `attempts < max_attempts`, the job goes back to `queued`, with `run_after = now() + backoff(attempts)` (exponential).
   - Otherwise the job becomes `failed`, with `last_error` recorded, and the document's status becomes `failed`.
4. **Fenced completion.** The final `indexed`/`failed` update includes `WHERE locked_by=<worker_id> AND status='processing'`. A stale worker whose job was re-queued and re-claimed therefore can't overwrite the new owner's result.
5. **Idempotent steps.** Re-indexing a document deletes its existing chunks and inserts the new ones in the same transaction, so a retry never duplicates chunks.

### Throttled injection scanning

- The scan step sends ≤512-token chunk windows to the detector (ADR-0015).
- A client-side token bucket keeps calls under the detector's limit: 30 RPM for Groq Prompt Guard. Ingestion uses a lower-priority share of that bucket, so chat-time scans are never starved.
- On HTTP 429 it retries with exponential backoff + jitter, honouring `Retry-After`. Heartbeats continue during waits, so the lease doesn't expire.
- Repeated 429s beyond a retry cap release the job back to `queued` with a later `run_after`. They don't mark it failed, because rate limiting isn't a document error.

## Consequences and tradeoffs

- We own retries, backoff and stuck-job recovery. The lease rules are small, but they must be covered by tests:
  - a worker killed mid-job is re-queued after its lease expires
  - a stale worker can't complete a re-claimed job
  - after `max_attempts` the job and document become `failed`
  - a 429 storm delays the job without failing it
- **Large documents index slowly.** At ~30 windows per minute, a 300-window document takes about 10 minutes just to scan. The admin UI shows `processing` with progress (windows scanned / total) rather than appearing stuck. That's fine at demo scale, and visitors can't upload.
- The lease length trades recovery speed (short) against false expiry during long batches (long). Heartbeats make a short lease safe.
- An in-process worker shares CPU with request handling. That's acceptable at demo scale.
- No dependency risk, and the code is short and fully explainable.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | No extra service. |
| CPU / Windows laptop | No Redis or broker process. |
| Hiring signal | `SKIP LOCKED` + leases + fencing + rate-limit backoff are classic systems-design answers. |
| Explainable | Every state transition is a visible SQL update. |

## Revisit when

There is sustained concurrent ingestion, scan throughput becomes a bottleneck (switch the detector to local ONNX, ADR-0015), or scheduling needs exceed simple intervals.

## Sources

- https://pypi.org/pypi/procrastinate
- https://lab.abilian.com/Tech/Python/Useful%20Libraries/Job%20queues
- https://console.groq.com/docs/rate-limits
