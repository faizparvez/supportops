"""Hand-made retrieved chunks for prompt, citation and abstention tests."""

from uuid import UUID

from supportops.retrieval.retriever import RetrievedChunk


def make_chunk(
    n: int,
    *,
    title: str = "Returns and refunds",
    text: str = "Returns are accepted within 30 days.",
    rerank_score: float | None = None,
    cosine: float = 0.8,
) -> RetrievedChunk:
    """Chunk number `n`, with readable IDs: chunk UUID(int=n), document UUID(int=100 + n)."""
    return RetrievedChunk(
        chunk_id=UUID(int=n),
        document_id=UUID(int=100 + n),
        title=title,
        text=text,
        metadata={},
        ordinal=0,
        vector_rank=n,
        fts_rank=None,
        rrf_score=1 / (60 + n),
        cosine=cosine,
        rerank_score=rerank_score,
    )
