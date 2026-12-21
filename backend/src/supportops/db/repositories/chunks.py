"""A tenant's chunks: the searchable pieces of its indexed documents (spec 03)."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import delete, exists, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from supportops.db.models import Chunk


@dataclass(frozen=True)
class NewChunk:
    """One chunk ready to write: its text, vector and where it came from in the document."""

    ordinal: int
    text: str
    embedding: list[float]
    embedding_model: str
    metadata: dict[str, Any]


async def replace_chunks(
    session: AsyncSession, tenant_id: UUID, document_id: UUID, chunks: Sequence[NewChunk]
) -> int:
    """Swap a document's chunks for new ones; returns how many were written.

    Delete then insert, inside the worker's fenced transaction, so running a job twice leaves
    exactly one set of chunks (R30).
    """
    await session.execute(
        delete(Chunk).where(Chunk.tenant_id == tenant_id, Chunk.document_id == document_id)
    )
    if chunks:
        await session.execute(
            insert(Chunk),
            [
                {
                    "tenant_id": tenant_id,
                    "document_id": document_id,
                    "ordinal": chunk.ordinal,
                    "text": chunk.text,
                    "embedding": chunk.embedding,
                    "embedding_model": chunk.embedding_model,
                    "metadata_": chunk.metadata,
                }
                for chunk in chunks
            ],
        )
    return len(chunks)


async def other_model_exists(session: AsyncSession, tenant_id: UUID, model_id: str) -> bool:
    """True if the tenant has chunks from another embedding model (R29).

    Vectors from two models can't be compared, so the worker refuses to mix them in one index.
    """
    query = select(exists().where(Chunk.tenant_id == tenant_id, Chunk.embedding_model != model_id))
    return bool((await session.execute(query)).scalar())
