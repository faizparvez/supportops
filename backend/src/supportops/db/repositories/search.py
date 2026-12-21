"""Hybrid search over a tenant's chunks: vector top-N plus OR full-text top-N, fused (R7-R11).

Four statements in the caller's transaction, which must be a tenant_session (forced RLS), and
each candidate query also filters tenant_id and embedding_model itself (R7, R10).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from supportops.retrieval.embedder import INDEX_MODEL_ID
from supportops.retrieval.fusion import rank_by_distance, rrf_fuse

# Re-sorted by exact distance (pgvector README, "iterative index scans"): relaxed_order may
# return rows slightly out of order. `distance + 0` stops the planner reusing the index order.
VECTOR_CANDIDATES = text(
    """
    WITH candidates AS MATERIALIZED (
      SELECT id, embedding <=> CAST(:qvec AS vector) AS distance
      FROM chunks
      WHERE tenant_id = :tenant_id AND embedding_model = :model_id
      ORDER BY distance
      LIMIT :k
    )
    SELECT id, distance FROM candidates ORDER BY distance + 0, id
    """
)

# plainto_tsquery parses the raw question safely (operators and punctuation ignored, words
# stemmed, stopwords dropped) and joins the quoted lexemes with &. Rewriting & to | gives OR
# semantics; the cast back reads only those already-normalized lexemes (design D2).
FULL_TEXT_CANDIDATES = text(
    """
    WITH q AS (
      SELECT replace(plainto_tsquery('english', :query_text)::text, ' & ', ' | ')::tsquery
        AS query
    )
    SELECT c.id, ts_rank_cd(c.tsv, q.query) AS score
    FROM chunks c, q
    WHERE c.tenant_id = :tenant_id AND c.embedding_model = :model_id AND c.tsv @@ q.query
    ORDER BY score DESC, c.id
    LIMIT :k
    """
)

# The cast makes the bound list a uuid[] whatever psycopg infers (design D5). Cosine for every
# hit, including those found only by full text, because abstention may compare it (R33).
HIT_DETAILS = text(
    """
    SELECT c.id, c.document_id, d.title, c.text, c.metadata, c.ordinal,
           1 - (c.embedding <=> CAST(:qvec AS vector)) AS cosine
    FROM chunks c
    JOIN documents d ON d.tenant_id = c.tenant_id AND d.id = c.document_id
    WHERE c.tenant_id = :tenant_id AND c.id = ANY(CAST(:ids AS uuid[]))
    """
)


@dataclass(frozen=True)
class SearchHit:
    """One fused result. A rank is None when that search side didn't find the chunk."""

    chunk_id: UUID
    document_id: UUID
    title: str
    text: str
    metadata: dict[str, Any]
    ordinal: int
    vector_rank: int | None
    fts_rank: int | None
    rrf_score: float
    cosine: float


def _vector_literal(vector: Sequence[float]) -> str:
    """pgvector's text form, "[0.1,0.2,...]", cast to vector in the SQL."""
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"


async def hybrid_search(
    session: AsyncSession,
    tenant_id: UUID,
    query_text: str,
    query_vector: list[float],
    k: int,
    *,
    rrf_k: int,
    ef_search: int,
    model_id: str = INDEX_MODEL_ID,
) -> list[SearchHit]:
    """Find a tenant's best `k` chunks for a question, best first.

    Vector search catches paraphrases; full text catches exact terms such as order numbers and
    product names. Each side returns its top `k`, and RRF keeps the best `k` overall.
    """
    # SET takes no bind parameters. int() is the injection guard for the rendered value.
    await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    await session.execute(text(f"SET LOCAL hnsw.ef_search = {int(ef_search)}"))

    qvec = _vector_literal(query_vector)
    scope = {"tenant_id": tenant_id, "model_id": model_id, "k": k}
    vector_rows = await session.execute(VECTOR_CANDIDATES, {**scope, "qvec": qvec})
    vector_ids = rank_by_distance([(row.id, row.distance) for row in vector_rows])
    fts_rows = await session.execute(FULL_TEXT_CANDIDATES, {**scope, "query_text": query_text})
    fts_ids = [row.id for row in fts_rows]

    fused = rrf_fuse(vector_ids, fts_ids, rrf_k=rrf_k, limit=k)
    if not fused:
        return []
    details = await session.execute(
        HIT_DETAILS, {"tenant_id": tenant_id, "qvec": qvec, "ids": [f.chunk_id for f in fused]}
    )
    by_id = {row.id: row for row in details}
    return [
        SearchHit(
            chunk_id=f.chunk_id,
            document_id=by_id[f.chunk_id].document_id,
            title=by_id[f.chunk_id].title,
            text=by_id[f.chunk_id].text,
            metadata=by_id[f.chunk_id].metadata,
            ordinal=by_id[f.chunk_id].ordinal,
            vector_rank=f.vector_rank,
            fts_rank=f.fts_rank,
            rrf_score=f.score,
            cosine=float(by_id[f.chunk_id].cosine),
        )
        for f in fused
        if f.chunk_id in by_id
    ]
