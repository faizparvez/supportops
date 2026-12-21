"""Leases, retries and the completion fence (spec 03, R14, R18, R19, R21, R22; AC12-AC15).

Written before the worker (R41). Each test starts from `two_tenants`, which has no claimable
job, and checks that before queueing its own.
"""

import asyncio
import math

import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from support.embedders import FakeEmbedder, fake_vector
from support.tenants import TwoTenants
from support.worker import (
    assert_no_claimable_jobs,
    chunk_rows,
    document_row,
    expire_lease,
    job_row,
    make_worker,
    move_run_after_back,
    queue_document,
)

pytestmark = pytest.mark.integration


def close_to(a: list[float], b: list[float]) -> bool:
    """pgvector stores 32-bit floats, so compare within float32 precision."""
    return len(a) == len(b) and all(
        math.isclose(x, y, abs_tol=1e-6) for x, y in zip(a, b, strict=True)
    )


# AC12: a dead worker's job is re-queued with a backoff, then another worker finishes it.
async def test_expired_lease_requeues(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    document_id, job_id = queue_document(owner_conn, tenant)
    dead = make_worker(app_engine, worker_id="dead", job_backoff_base_seconds=60)
    claimed = await dead.claim()
    assert claimed is not None and claimed.job_id == job_id
    assert document_row(owner_conn, tenant, document_id)["status"] == "processing"

    # The "dead" worker never completes; its lease runs out.
    expire_lease(owner_conn, tenant, job_id)
    survivor = make_worker(app_engine, worker_id="survivor", job_backoff_base_seconds=60)
    assert await survivor.expire_leases() == 1

    job = job_row(owner_conn, tenant, job_id)
    assert job["status"] == "queued"
    assert job["locked_by"] is None
    assert job["waiting"], "run_after = now() + backoff(1) is in the future"
    assert document_row(owner_conn, tenant, document_id)["status"] == "queued"
    assert await survivor.claim() is None, "the backoff keeps it unclaimable for now"

    move_run_after_back(owner_conn, tenant, job_id)
    assert await survivor.drain() == 1

    job = job_row(owner_conn, tenant, job_id)
    assert (job["status"], job["attempts"]) == ("done", 2)
    assert document_row(owner_conn, tenant, document_id)["status"] == "indexed"


# AC13: an expired lease at max_attempts fails the job and document, and drops the bytes.
async def test_expired_at_max_fails(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    document_id, job_id = queue_document(owner_conn, tenant, max_attempts=2)
    worker = make_worker(app_engine)

    for _ in range(2):
        assert await worker.claim() is not None
        expire_lease(owner_conn, tenant, job_id)
        assert await worker.expire_leases() == 1

    job = job_row(owner_conn, tenant, job_id)
    assert (job["status"], job["attempts"]) == ("failed", 2)
    document = document_row(owner_conn, tenant, document_id)
    assert document["status"] == "failed"
    assert document["error"] == "Indexing did not finish after 2 attempts"
    assert not document["has_content"]


# AC13: an unexpected error is retried until max_attempts, then fails with a generic message.
async def test_retries_until_max_then_fails(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    document_id, job_id = queue_document(owner_conn, tenant)
    embedder = FakeEmbedder(error=RuntimeError("internal detail /srv/models"))
    worker = make_worker(app_engine, embedder=embedder)

    assert await worker.drain() == 3

    assert embedder.calls == 3
    job = job_row(owner_conn, tenant, job_id)
    assert (job["status"], job["attempts"]) == ("failed", 3)
    assert job["last_error"].startswith("RuntimeError: internal detail")
    document = document_row(owner_conn, tenant, document_id)
    assert document["status"] == "failed"
    assert document["error"] == "Indexing failed after 3 attempts"
    assert "internal detail" not in document["error"]
    assert not document["has_content"]
    assert chunk_rows(owner_conn, tenant, document_id) == []


# AC14: a worker that lost its lease can't write; the new owner's chunks are the ones kept.
async def test_stale_worker_completion_is_fenced(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    document_id, job_id = queue_document(owner_conn, tenant)
    worker_a = make_worker(app_engine, embedder=FakeEmbedder(salt="a"), worker_id="a")
    worker_b = make_worker(app_engine, embedder=FakeEmbedder(salt="b"), worker_id="b")

    job_a = await worker_a.claim()
    assert job_a is not None
    expire_lease(owner_conn, tenant, job_id)
    assert await worker_b.expire_leases() == 1
    job_b = await worker_b.claim()
    assert job_b is not None and job_b.job_id == job_id

    chunks_a = await worker_a.prepare(job_a)
    assert await worker_a.complete(job_a, chunks_a) is False
    assert chunk_rows(owner_conn, tenant, document_id) == []
    assert job_row(owner_conn, tenant, job_id)["locked_by"] == "b"

    chunks_b = await worker_b.prepare(job_b)
    assert await worker_b.complete(job_b, chunks_b) is True

    stored = chunk_rows(owner_conn, tenant, document_id)
    assert stored
    for chunk in stored:
        assert close_to(chunk["embedding"], fake_vector(chunk["text"], salt="b"))
        assert not close_to(chunk["embedding"], fake_vector(chunk["text"], salt="a"))
    assert job_row(owner_conn, tenant, job_id)["status"] == "done"
    assert document_row(owner_conn, tenant, document_id)["status"] == "indexed"


# AC14: a stale worker's failure report is fenced too, so it can't fail someone else's job.
async def test_stale_worker_failure_is_fenced(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    document_id, job_id = queue_document(owner_conn, tenant)
    worker_a = make_worker(app_engine, worker_id="a")
    worker_b = make_worker(app_engine, worker_id="b")

    job_a = await worker_a.claim()
    assert job_a is not None
    expire_lease(owner_conn, tenant, job_id)
    await worker_b.expire_leases()
    assert await worker_b.claim() is not None

    assert await worker_a.record_failure(job_a, RuntimeError("late")) is False
    job = job_row(owner_conn, tenant, job_id)
    assert (job["status"], job["locked_by"]) == ("processing", "b")
    assert document_row(owner_conn, tenant, document_id)["status"] == "processing"


# AC15: two workers draining at once process each job exactly once.
async def test_two_workers_process_each_job_once(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    queued = [queue_document(owner_conn, tenant) for _ in range(10)]
    first = make_worker(app_engine, worker_id="first")
    second = make_worker(app_engine, worker_id="second")

    processed = await asyncio.gather(first.drain(), second.drain())

    assert sum(processed) == 10
    for document_id, job_id in queued:
        job = job_row(owner_conn, tenant, job_id)
        assert (job["status"], job["attempts"]) == ("done", 1)
        assert document_row(owner_conn, tenant, document_id)["status"] == "indexed"
