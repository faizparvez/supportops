"""A tenant's documents: uploads and seed files, from queued to indexed or failed (spec 03).

Every time comes from the database's now(), so the API, the worker and the seeder agree on it.
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from supportops.db.models import Chunk, Document


@dataclass(frozen=True)
class DocumentSummary:
    """What the admin list shows. Deliberately without bytes, hash or chunk text (R11)."""

    id: UUID
    title: str
    source_type: str
    size_bytes: int
    status: str
    error: str | None
    chunk_count: int
    created_at: datetime
    updated_at: datetime


async def create_document(
    session: AsyncSession,
    tenant_id: UUID,
    *,
    title: str,
    filename: str,
    source_type: str,
    content: bytes,
    uploaded_by: UUID | None,
    document_id: UUID | None = None,
) -> Document:
    """Store an upload or seed file as `queued`; the worker indexes it later (R7, R33)."""
    statement = (
        insert(Document)
        .values(
            id=document_id or uuid4(),
            tenant_id=tenant_id,
            title=title,
            filename=filename,
            source_type=source_type,
            content=content,
            content_sha256=hashlib.sha256(content).hexdigest(),
            size_bytes=len(content),
            status="queued",
            uploaded_by=uploaded_by,
        )
        .returning(Document)  # loads the server defaults (created_at) in the same round trip
    )
    return (await session.execute(statement)).scalar_one()


async def get_document(
    session: AsyncSession, tenant_id: UUID, document_id: UUID
) -> Document | None:
    """Load one document, bytes included: the worker reads them after a claim."""
    query = select(Document).where(Document.tenant_id == tenant_id, Document.id == document_id)
    return (await session.execute(query)).scalar_one_or_none()


async def list_documents(session: AsyncSession, tenant_id: UUID) -> list[DocumentSummary]:
    """The admin list, newest first, with each document's chunk count."""
    chunk_count = (
        select(func.count())
        .where(Chunk.tenant_id == tenant_id, Chunk.document_id == Document.id)
        .correlate(Document)
        .scalar_subquery()
    )
    # Named columns only, so content, the hash and chunk text can never reach the response.
    query = (
        select(
            Document.id,
            Document.title,
            Document.source_type,
            Document.size_bytes,
            Document.status,
            Document.error,
            chunk_count.label("chunk_count"),
            Document.created_at,
            Document.updated_at,
        )
        .where(Document.tenant_id == tenant_id)
        .order_by(Document.created_at.desc(), Document.id)
    )
    return [DocumentSummary(**row._mapping) for row in await session.execute(query)]


async def requeue_document(
    session: AsyncSession, tenant_id: UUID, document_id: UUID, *, content: bytes
) -> None:
    """Give a seed document new bytes and send it back to `queued` (the seeder's R34 path)."""
    await session.execute(
        update(Document)
        .where(Document.tenant_id == tenant_id, Document.id == document_id)
        .values(
            content=content,
            content_sha256=hashlib.sha256(content).hexdigest(),
            size_bytes=len(content),
            status="queued",
            error=None,
            updated_at=func.now(),
        )
    )


async def set_document_status(
    session: AsyncSession,
    tenant_id: UUID,
    document_id: UUID,
    status: str,
    *,
    error: str | None = None,
    clear_content: bool = False,
) -> None:
    """Move a document to a new status; `error` is always written, so None clears it.

    `clear_content` drops the bytes once the document is indexed or failed (ADR-0004).
    """
    values: dict[str, Any] = {"status": status, "error": error, "updated_at": func.now()}
    if status == "indexed":
        values["indexed_at"] = func.now()
    if clear_content:
        values["content"] = None
    await session.execute(
        update(Document)
        .where(Document.tenant_id == tenant_id, Document.id == document_id)
        .values(**values)
    )
