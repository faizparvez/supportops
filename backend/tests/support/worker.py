"""Worker test helpers: build a worker with the fake embedder, and owner SQL to set up or inspect.

Bait rule: worker tests start from the base `two_tenants` fixture, never
`two_tenants_with_job_bait`, because `drain()` claims jobs in every tenant. Each test calls
`assert_no_claimable_jobs()` before queueing its own, so a fixture mix-up fails loudly.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID, uuid4

import psycopg
from sqlalchemy.ext.asyncio import AsyncEngine

from support.embedders import FAKE_MODEL_ID, FakeEmbedder
from support.settings import make_settings
from support.tenants import set_tenant
from supportops.jobs.worker import Worker

MARKDOWN = b"# Returns\n\nRefunds are issued within 30 days of delivery.\n\n## Final sale\n\nNo.\n"


def make_worker(
    engine: AsyncEngine,
    *,
    embedder: FakeEmbedder | None = None,
    worker_id: str | None = None,
    **settings: Any,
) -> Worker:
    """A worker on the app-role engine with a fake embedder; retries run at once by default."""
    fake = embedder if embedder is not None else FakeEmbedder()
    values: dict[str, Any] = {"job_backoff_base_seconds": 0}
    values.update(settings)
    return Worker(
        engine,
        make_settings(**values),
        embedder_factory=lambda: fake,
        index_model_id=FAKE_MODEL_ID,
        worker_id=worker_id,
    )


@contextmanager
def as_tenant(conn: psycopg.Connection, tenant_id: UUID) -> Iterator[psycopg.Connection]:
    """One owner transaction with the tenant set: FORCE RLS applies to the owner too."""
    with conn.transaction():
        set_tenant(conn, tenant_id)
        yield conn


def queue_document(
    conn: psycopg.Connection,
    tenant_id: UUID,
    *,
    content: bytes = MARKDOWN,
    source_type: str = "md",
    max_attempts: int = 3,
) -> tuple[UUID, UUID]:
    """Insert a queued document and its queued job, as an upload would. Returns (doc, job)."""
    document_id, job_id = uuid4(), uuid4()
    with as_tenant(conn, tenant_id):
        conn.execute(
            "INSERT INTO documents (id, tenant_id, title, filename, source_type, content,"
            " content_sha256, size_bytes, status)"
            " VALUES (%s, %s, 'Test doc', %s, %s, %s, 'x', %s, 'queued')",
            (document_id, tenant_id, f"doc.{source_type}", source_type, content, len(content)),
        )
        conn.execute(
            "INSERT INTO jobs (id, tenant_id, document_id, max_attempts) VALUES (%s, %s, %s, %s)",
            (job_id, tenant_id, document_id, max_attempts),
        )
    return document_id, job_id


def expire_lease(conn: psycopg.Connection, tenant_id: UUID, job_id: UUID) -> None:
    """Pretend the lease ran out, as if the worker holding it died."""
    with as_tenant(conn, tenant_id):
        conn.execute(
            "UPDATE jobs SET lease_expires_at = now() - interval '1 second' WHERE id = %s",
            (job_id,),
        )


def move_run_after_back(conn: psycopg.Connection, tenant_id: UUID, job_id: UUID) -> None:
    """Skip a retry's backoff wait, so the next claim can take the job at once."""
    with as_tenant(conn, tenant_id):
        conn.execute(
            "UPDATE jobs SET run_after = now() - interval '1 second' WHERE id = %s", (job_id,)
        )


def job_row(conn: psycopg.Connection, tenant_id: UUID, job_id: UUID) -> dict[str, Any]:
    """The job's columns, plus whether run_after is still in the future."""
    with as_tenant(conn, tenant_id):
        cursor = conn.execute(
            "SELECT status, attempts, max_attempts, locked_by, lease_expires_at, last_error,"
            " run_after > now() AS waiting FROM jobs WHERE id = %s AND tenant_id = %s",
            (job_id, tenant_id),
        )
        names = [column.name for column in cursor.description or []]
        row = cursor.fetchone()
    assert row is not None, "job not found"
    return dict(zip(names, row, strict=True))


def document_row(
    conn: psycopg.Connection, tenant_id: UUID, document_id: UUID
) -> dict[str, Any] | None:
    """The document's status, error and whether its bytes remain; None if not in this tenant."""
    with as_tenant(conn, tenant_id):
        row = conn.execute(
            "SELECT status, error, content IS NOT NULL, indexed_at IS NOT NULL"
            " FROM documents WHERE id = %s AND tenant_id = %s",
            (document_id, tenant_id),
        ).fetchone()
    if row is None:
        return None
    return {"status": row[0], "error": row[1], "has_content": row[2], "indexed": row[3]}


def chunk_rows(
    conn: psycopg.Connection, tenant_id: UUID, document_id: UUID
) -> list[dict[str, Any]]:
    """The document's chunks in order, with the embedding parsed back into floats."""
    with as_tenant(conn, tenant_id):
        rows = conn.execute(
            "SELECT id, tenant_id, ordinal, text, embedding::text, embedding_model, metadata"
            " FROM chunks WHERE document_id = %s ORDER BY ordinal",
            (document_id,),
        ).fetchall()
    return [
        {
            "id": row[0],
            "tenant_id": row[1],
            "ordinal": row[2],
            "text": row[3],
            "embedding": [float(x) for x in row[4].strip("[]").split(",")],
            "embedding_model": row[5],
            "metadata": row[6],
        }
        for row in rows
    ]


def assert_no_claimable_jobs(conn: psycopg.Connection) -> None:
    """Fail if any tenant has a queued or processing job (bait, or a test's leftovers)."""
    with conn.transaction():
        tenant_ids = [row[0] for row in conn.execute("SELECT id FROM tenants").fetchall()]
        active = 0
        for tenant_id in tenant_ids:
            set_tenant(conn, tenant_id)
            row = conn.execute(
                "SELECT count(*) FROM jobs WHERE tenant_id = %s"
                " AND status IN ('queued', 'processing')",
                (tenant_id,),
            ).fetchone()
            active += row[0] if row else 0
    assert active == 0, f"{active} claimable job(s): use two_tenants, not the bait fixture"
