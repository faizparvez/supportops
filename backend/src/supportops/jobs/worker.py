"""The ingestion worker: one small class, run as a command or as a task inside the API (R13).

A job's life is a few short transactions, each scoped to one tenant with `tenant_session()`:
claim it under a lease, do the slow work (split + embed) outside any transaction, then write
the result in one transaction that first checks this worker still holds the lease (the fence).
A worker that dies mid-job leaves an expired lease, which the next poll re-queues or fails.
"""

import asyncio
import contextlib
import logging
import os
import secrets
import socket
from dataclasses import dataclass
from typing import cast
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.config import Settings
from supportops.db.repositories import jobs
from supportops.db.repositories.chunks import NewChunk, other_model_exists, replace_chunks
from supportops.db.repositories.documents import get_document, set_document_status
from supportops.db.repositories.tenants import list_tenant_ids
from supportops.db.session import tenant_session, transaction
from supportops.ingestion import errors
from supportops.ingestion.chunking import SplitSettings, split_document
from supportops.ingestion.errors import DocumentError
from supportops.ingestion.filetypes import SourceType
from supportops.retrieval.embedder import (
    EMBEDDING_DIMENSION,
    INDEX_MODEL_ID,
    Embedder,
    EmbedderFactory,
    FastembedEmbedder,
)

logger = logging.getLogger(__name__)

LAST_ERROR_MAX_CHARS = 500


class LeaseLost(Exception):
    """Internal: the fence matched no row, so this worker's transaction must roll back."""


def new_worker_id() -> str:
    """A name unique to this process and this Worker, stored in `jobs.locked_by` (R15).

    Host and PID help a human read the logs; the random part keeps two workers in one process
    (as in the tests) apart.
    """
    return f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(4)}"


@dataclass(frozen=True)
class ClaimedJob:
    """Everything the worker needs after the claim transaction has committed."""

    job_id: UUID
    tenant_id: UUID
    document_id: UUID
    attempts: int
    max_attempts: int
    source_type: SourceType | None  # None, like content, when the document row is gone
    content: bytes | None


class Worker:
    """Claims ingestion jobs across tenants and processes them one at a time."""

    def __init__(
        self,
        engine: AsyncEngine,
        settings: Settings,
        *,
        embedder_factory: EmbedderFactory | None = None,
        index_model_id: str = INDEX_MODEL_ID,
        worker_id: str | None = None,
    ) -> None:
        self.engine = engine
        self.settings = settings
        self.index_model_id = index_model_id  # overridden only by tests (R29)
        self.worker_id = worker_id or new_worker_id()
        self._embedder_factory: EmbedderFactory = embedder_factory or (
            lambda: FastembedEmbedder(settings.models_dir, settings.onnx_threads)
        )
        # Built on the first job, then kept: loading the model takes seconds and ~100 MB (R28).
        self._embedder: Embedder | None = None
        self._limits = SplitSettings(
            chunk_size=settings.chunk_size_chars,
            chunk_overlap=settings.chunk_overlap_chars,
            max_pdf_pages=settings.max_pdf_pages,
            max_chunks=settings.max_chunks_per_document,
        )
        # Set by an upload so an idle loop polls now instead of after WORKER_POLL_SECONDS (R23).
        self._wake = asyncio.Event()

    def wake(self) -> None:
        """Ask the loop to poll now: called by the upload route after it commits (R23)."""
        self._wake.set()

    async def run_forever(self) -> None:
        """Poll until cancelled: straight on after a job, else sleep until woken or timed out.

        Any exception from a poll (Neon unreachable, a bug) is logged and the loop goes on, so
        the worker never dies silently inside the API process (R17).
        """
        poll_seconds = self.settings.worker_poll_seconds or 1
        while True:
            # Cleared before the poll, not after the sleep, so a wake() that arrives while a poll
            # is running isn't lost: the sleep below then returns at once.
            self._wake.clear()
            try:
                claimed = await self.run_once()
            except Exception:  # not CancelledError, which must end the loop at shutdown
                logger.exception("Worker poll failed; trying again at the next poll")
                claimed = False
            if claimed:
                continue
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=poll_seconds)

    def backoff(self, attempts: int) -> int:
        """Seconds before retry number `attempts`: base, 2x base, 4x base, ... (R19)."""
        # int(): typeshed types int ** int as Any, since a negative exponent gives a float.
        return int(self.settings.job_backoff_base_seconds * 2 ** (attempts - 1))

    async def _tenant_ids(self) -> list[UUID]:
        # The only transaction without a tenant: `tenants` has no RLS (ADR-0013).
        async with transaction(self.engine) as session:
            return await list_tenant_ids(session)

    async def expire_leases(self) -> int:
        """Re-queue or fail every job whose lease ran out; returns how many (R19).

        One transaction per expired job, so one bad row can't hold the others back.
        """
        expired = 0
        for tenant_id in await self._tenant_ids():
            while True:
                async with tenant_session(self.engine, tenant_id) as session:
                    job = await jobs.find_expired_job(session, tenant_id)
                    if job is None:
                        break
                    if job.attempts < job.max_attempts:
                        changed = await jobs.expire_job(
                            session,
                            tenant_id,
                            job.id,
                            requeue_after_seconds=self.backoff(job.attempts),
                            last_error="Lease expired",
                        )
                        if changed:
                            await set_document_status(session, tenant_id, job.document_id, "queued")
                    else:
                        changed = await jobs.expire_job(
                            session,
                            tenant_id,
                            job.id,
                            requeue_after_seconds=None,
                            last_error="Lease expired",
                        )
                        if changed:
                            await set_document_status(
                                session,
                                tenant_id,
                                job.document_id,
                                "failed",
                                error=f"Indexing did not finish after {job.attempts} attempts",
                                clear_content=True,
                            )
                if changed:
                    expired += 1
                    logger.warning(
                        "Lease expired: job %s (tenant %s, document %s, attempt %d of %d, was %s)",
                        job.id,
                        tenant_id,
                        job.document_id,
                        job.attempts,
                        job.max_attempts,
                        job.locked_by,
                    )
        return expired

    async def claim(self) -> ClaimedJob | None:
        """Lease the next runnable job, trying tenants in slug order; None if there is none (R18).

        The claim, the document's move to `processing` and the read of its bytes commit together.
        """
        for tenant_id in await self._tenant_ids():
            async with tenant_session(self.engine, tenant_id) as session:
                job = await jobs.claim_next_job(
                    session,
                    tenant_id,
                    worker_id=self.worker_id,
                    lease_seconds=self.settings.job_lease_seconds,
                )
                if job is None:
                    continue
                await set_document_status(session, tenant_id, job.document_id, "processing")
                document = await get_document(session, tenant_id, job.document_id)
                return ClaimedJob(
                    job_id=job.id,
                    tenant_id=tenant_id,
                    document_id=job.document_id,
                    attempts=job.attempts,
                    max_attempts=job.max_attempts,
                    # The column is a plain str, but its CHECK allows only 'md' and 'pdf'.
                    source_type=cast("SourceType", document.source_type) if document else None,
                    content=document.content if document else None,
                )
        return None

    async def _get_embedder(self) -> Embedder:
        if self._embedder is None:
            # Loading the model is slow CPU work, so it runs in a thread like embedding (R28).
            self._embedder = await asyncio.to_thread(self._embedder_factory)
        return self._embedder

    async def prepare(self, job: ClaimedJob) -> list[NewChunk]:
        """Split and embed the document, outside any transaction; raises DocumentError (R28, R29).

        Parsing and embedding run in a thread, so in lifespan mode the API keeps serving.
        """
        if job.content is None or job.source_type is None:
            raise DocumentError(errors.CONTENT_MISSING)
        embedder = await self._get_embedder()
        # Checked before any parsing or embedding work is spent (R29).
        if embedder.model_id != self.index_model_id:
            raise DocumentError(errors.MODEL_MISMATCH)
        drafts = await asyncio.to_thread(split_document, job.source_type, job.content, self._limits)
        vectors = await asyncio.to_thread(embedder.embed, [draft.text for draft in drafts])
        if len(vectors) != len(drafts) or any(len(v) != EMBEDDING_DIMENSION for v in vectors):
            raise DocumentError(errors.MODEL_MISMATCH)
        return [
            NewChunk(
                ordinal=draft.ordinal,
                text=draft.text,
                embedding=vector,
                embedding_model=embedder.model_id,
                metadata=draft.metadata,
            )
            for draft, vector in zip(drafts, vectors, strict=True)
        ]

    async def complete(self, job: ClaimedJob, chunks: list[NewChunk]) -> bool:
        """Write the chunks if this worker still holds the lease; False if it was lost (R21, R30).

        The fence runs first in the transaction. If it matches no row, raising LeaseLost rolls
        back the transaction, so nothing from this worker is written.
        """
        try:
            async with tenant_session(self.engine, job.tenant_id) as session:
                if not await jobs.fence_job(
                    session, job.tenant_id, job.job_id, worker_id=self.worker_id, status="done"
                ):
                    raise LeaseLost
                # Inside the fenced transaction, so the check and the write see the same chunks.
                if await other_model_exists(session, job.tenant_id, self.index_model_id):
                    raise DocumentError(errors.MODEL_MISMATCH)
                await replace_chunks(session, job.tenant_id, job.document_id, chunks)
                await set_document_status(
                    session, job.tenant_id, job.document_id, "indexed", clear_content=True
                )
        except LeaseLost:
            logger.info(
                "Job %s: lease lost, work discarded (worker %s)", job.job_id, self.worker_id
            )
            return False
        logger.info(
            "Indexed document %s (tenant %s, job %s): %d chunks",
            job.document_id,
            job.tenant_id,
            job.job_id,
            len(chunks),
        )
        return True

    async def record_failure(self, job: ClaimedJob, error: Exception) -> bool:
        """Fail or re-queue the job, fenced like complete(); False if the lease was lost (R22).

        A DocumentError fails at once (the same bytes would fail again). Anything else is retried
        with backoff until max_attempts. The admin only ever sees a fixed message.
        """
        tenant_id = job.tenant_id
        async with tenant_session(self.engine, tenant_id) as session:
            if isinstance(error, DocumentError):
                fenced = await jobs.fence_job(
                    session,
                    tenant_id,
                    job.job_id,
                    worker_id=self.worker_id,
                    status="failed",
                    last_error=error.message,
                )
                if fenced:
                    await set_document_status(
                        session,
                        tenant_id,
                        job.document_id,
                        "failed",
                        error=error.message,
                        clear_content=True,
                    )
                return fenced

            # Never shown by the API; cut so a huge message can't bloat the row.
            last_error = f"{type(error).__name__}: {error}"[:LAST_ERROR_MAX_CHARS]
            if job.attempts < job.max_attempts:
                fenced = await jobs.fence_job(
                    session,
                    tenant_id,
                    job.job_id,
                    worker_id=self.worker_id,
                    status="queued",
                    last_error=last_error,
                    requeue_after_seconds=self.backoff(job.attempts),
                )
                if fenced:
                    await set_document_status(session, tenant_id, job.document_id, "queued")
                return fenced

            fenced = await jobs.fence_job(
                session,
                tenant_id,
                job.job_id,
                worker_id=self.worker_id,
                status="failed",
                last_error=last_error,
            )
            if fenced:
                await set_document_status(
                    session,
                    tenant_id,
                    job.document_id,
                    "failed",
                    error=f"Indexing failed after {job.attempts} attempts",
                    clear_content=True,
                )
            return fenced

    async def run_once(self) -> bool:
        """Expire old leases, then claim and process one job; True if a job was claimed."""
        await self.expire_leases()
        job = await self.claim()
        if job is None:
            return False
        try:
            await self.complete(job, await self.prepare(job))
        except DocumentError as exc:
            logger.info(
                "Document %s (tenant %s, job %s) failed: %s",
                job.document_id,
                job.tenant_id,
                job.job_id,
                exc.message,
            )
            await self._record_failure_safely(job, exc)
        except Exception as exc:
            logger.exception(
                "Job %s (tenant %s, attempt %d of %d) raised",
                job.job_id,
                job.tenant_id,
                job.attempts,
                job.max_attempts,
            )
            await self._record_failure_safely(job, exc)
        return True

    async def _record_failure_safely(self, job: ClaimedJob, error: Exception) -> None:
        # If this fails too, the job stays `processing` until its lease expires and is retried.
        try:
            await self.record_failure(job, error)
        except Exception:
            logger.exception("Could not record the failure of job %s", job.job_id)

    async def drain(self) -> int:
        """Process jobs until none is claimable; returns how many were processed (--drain)."""
        processed = 0
        while await self.run_once():
            processed += 1
        return processed
