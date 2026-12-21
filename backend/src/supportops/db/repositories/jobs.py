"""The ingestion job queue: a Postgres table claimed with FOR UPDATE SKIP LOCKED (ADR-0006).

A job is `queued`, then `processing` under a lease held by one worker, then `done` or `failed`.
Every change is one UPDATE whose WHERE clause states the state it expects, so two workers can
never both win the same change. Times come from the database's now(), so workers agree on them.
"""

from datetime import timedelta
from typing import Any, cast
from uuid import UUID

from sqlalchemy import CursorResult, exists, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from supportops.db.models import Job

ACTIVE = ("queued", "processing")


async def enqueue_job(
    session: AsyncSession, tenant_id: UUID, document_id: UUID, *, max_attempts: int
) -> Job:
    """Queue a document for indexing. The partial unique index allows one active job each."""
    statement = (
        insert(Job)
        .values(tenant_id=tenant_id, document_id=document_id, max_attempts=max_attempts)
        .returning(Job)
    )
    return (await session.execute(statement)).scalar_one()


async def has_active_job(session: AsyncSession, tenant_id: UUID, document_id: UUID) -> bool:
    """True if the document is already queued or being indexed (the seeder leaves it alone)."""
    query = select(
        exists().where(
            Job.tenant_id == tenant_id, Job.document_id == document_id, Job.status.in_(ACTIVE)
        )
    )
    return bool((await session.execute(query)).scalar())


async def claim_next_job(
    session: AsyncSession, tenant_id: UUID, *, worker_id: str, lease_seconds: int
) -> Job | None:
    """Take the oldest runnable job and lease it to this worker (R18).

    SKIP LOCKED means two workers never wait on, or both take, the same row: each one skips
    rows another transaction has locked and takes the next.
    """
    candidate = (
        select(Job.id)
        .where(Job.tenant_id == tenant_id, Job.status == "queued", Job.run_after <= func.now())
        .order_by(Job.created_at, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    job_id = (await session.execute(candidate)).scalar_one_or_none()
    if job_id is None:
        return None
    claim = (
        update(Job)
        .where(Job.tenant_id == tenant_id, Job.id == job_id)
        .values(
            status="processing",
            locked_by=worker_id,
            lease_expires_at=func.now() + timedelta(seconds=lease_seconds),
            attempts=Job.attempts + 1,
            updated_at=func.now(),
        )
        .returning(Job)
    )
    return (await session.execute(claim)).scalar_one()


async def find_expired_job(session: AsyncSession, tenant_id: UUID) -> Job | None:
    """One `processing` job whose lease has run out: its worker died or is too slow (R19)."""
    query = (
        select(Job)
        .where(
            Job.tenant_id == tenant_id,
            Job.status == "processing",
            Job.lease_expires_at < func.now(),
        )
        .order_by(Job.lease_expires_at, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    return (await session.execute(query)).scalar_one_or_none()


async def expire_job(
    session: AsyncSession,
    tenant_id: UUID,
    job_id: UUID,
    *,
    requeue_after_seconds: int | None,
    last_error: str,
) -> bool:
    """Take an expired lease back: re-queue after a delay, or fail if None. True if it changed.

    The WHERE clause re-checks the expiry, so a lease that was renewed meanwhile is left alone.
    """
    values: dict[str, Any] = {
        "locked_by": None,
        "lease_expires_at": None,
        "last_error": last_error,
        "updated_at": func.now(),
    }
    if requeue_after_seconds is None:
        values["status"] = "failed"
    else:
        values["status"] = "queued"
        values["run_after"] = func.now() + timedelta(seconds=requeue_after_seconds)
    statement = (
        update(Job)
        .where(
            Job.tenant_id == tenant_id,
            Job.id == job_id,
            Job.status == "processing",
            Job.lease_expires_at < func.now(),
        )
        .values(**values)
    )
    return cast("CursorResult[object]", await session.execute(statement)).rowcount == 1


async def fence_job(
    session: AsyncSession,
    tenant_id: UUID,
    job_id: UUID,
    *,
    worker_id: str,
    status: str,
    last_error: str | None = None,
    requeue_after_seconds: int | None = None,
) -> bool:
    """Finish a job only if this worker still holds it; False means the lease was lost (R21).

    The worker runs this first in its completion transaction. If another worker has taken the
    job over, zero rows match, and the caller rolls back everything it was about to write.
    """
    values: dict[str, Any] = {
        "status": status,
        "lease_expires_at": None,
        "last_error": last_error,
        "updated_at": func.now(),
    }
    if requeue_after_seconds is not None:
        values["locked_by"] = None
        values["run_after"] = func.now() + timedelta(seconds=requeue_after_seconds)
    statement = (
        update(Job)
        .where(
            Job.tenant_id == tenant_id,
            Job.id == job_id,
            Job.locked_by == worker_id,
            Job.status == "processing",
        )
        .values(**values)
    )
    return cast("CursorResult[object]", await session.execute(statement)).rowcount == 1
