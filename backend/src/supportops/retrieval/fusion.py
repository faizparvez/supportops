"""Reciprocal Rank Fusion of the vector and full-text candidate lists (R9, R11).

Pure functions, so the formula and the tie-break are unit-tested without a database.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class Fused:
    """One chunk after fusion. A rank is None when the chunk wasn't in that list."""

    chunk_id: UUID
    vector_rank: int | None
    fts_rank: int | None
    score: float


def rank_by_distance(candidates: Sequence[tuple[UUID, float]]) -> list[UUID]:
    """Order vector candidates by exact distance, then ID.

    pgvector's relaxed iterative scan can return rows slightly out of order, so the order is
    fixed here, and the ID tie-break makes equal distances deterministic.
    """
    return [chunk_id for chunk_id, _ in sorted(candidates, key=lambda c: (c[1], c[0]))]


def rrf_fuse(
    vector_ids: Sequence[UUID], fts_ids: Sequence[UUID], *, rrf_k: int, limit: int
) -> list[Fused]:
    """Combine two ranked lists: each chunk scores the sum of 1 / (rrf_k + rank), ranks from 1.

    RRF uses only positions, so cosine distances and ts_rank scores never need to be put on
    one scale. Ties are broken by chunk ID so the same input always gives the same order.
    """
    vector_rank = {chunk_id: rank for rank, chunk_id in enumerate(vector_ids, start=1)}
    fts_rank = {chunk_id: rank for rank, chunk_id in enumerate(fts_ids, start=1)}
    fused = []
    for chunk_id in vector_rank.keys() | fts_rank.keys():
        v, f = vector_rank.get(chunk_id), fts_rank.get(chunk_id)
        score = sum(1 / (rrf_k + rank) for rank in (v, f) if rank is not None)
        fused.append(Fused(chunk_id=chunk_id, vector_rank=v, fts_rank=f, score=score))
    fused.sort(key=lambda item: (-item.score, item.chunk_id))
    return fused[:limit]
