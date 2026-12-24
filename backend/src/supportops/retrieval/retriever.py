"""The chat's retriever: embed the question, hybrid search, then rerank (R12, R13, R33).

A LangChain BaseRetriever, so M4's graph can use it as a standard component. The tenant is
fixed when it is built from the caller's Principal, so it can't be pointed elsewhere later.
"""

import asyncio
from dataclasses import asdict, dataclass
from typing import Any, Self
from uuid import UUID

from langchain_core.callbacks import (
    AsyncCallbackManagerForRetrieverRun,
    CallbackManagerForRetrieverRun,
)
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from pydantic import SkipValidation
from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.auth.dependencies import Principal
from supportops.config import Settings
from supportops.db.repositories.search import SearchHit, hybrid_search
from supportops.db.session import tenant_session
from supportops.retrieval.embedder import Embedder
from supportops.retrieval.models import ModelCache
from supportops.retrieval.reranker import Reranker


@dataclass(frozen=True)
class RetrievedChunk:
    """A search hit plus its rerank score, which is None when the reranker didn't run."""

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
    rerank_score: float | None

    @classmethod
    def from_hit(cls, hit: SearchHit, rerank_score: float | None) -> Self:
        return cls(**asdict(hit), rerank_score=rerank_score)


class ChunkRetriever(BaseRetriever):
    """Embed → hybrid_search(top-N) → rerank to top_k, or keep the RRF order."""

    # SkipValidation: pydantic can't isinstance-check Protocols or engines, and needn't.
    engine: SkipValidation[AsyncEngine]
    tenant_id: UUID
    embedder: SkipValidation[Embedder]
    reranker: SkipValidation[Reranker | None]
    candidates: int
    top_k: int
    rrf_k: int
    ef_search: int

    @classmethod
    async def for_principal(
        cls, principal: Principal, engine: AsyncEngine, models: ModelCache, settings: Settings
    ) -> Self:
        """Build a retriever for the caller's tenant. The first call loads the models in a
        thread, so the event loop keeps serving other requests meanwhile."""
        embedder = await asyncio.to_thread(models.embedder)
        reranker = await asyncio.to_thread(models.reranker) if settings.reranker_enabled else None
        return cls(
            engine=engine,
            tenant_id=principal.tenant_id,
            embedder=embedder,
            reranker=reranker,
            candidates=settings.retrieval_candidates,
            top_k=settings.retrieval_top_k,
            rrf_k=settings.rrf_k,
            ef_search=settings.hnsw_ef_search,
        )

    async def retrieve(self, query: str) -> list[RetrievedChunk]:
        """The tenant's best top_k chunks for a question, best first."""
        vectors = await asyncio.to_thread(self.embedder.embed, [query])
        async with tenant_session(self.engine, self.tenant_id) as session:
            hits = await hybrid_search(
                session,
                self.tenant_id,
                query,
                vectors[0],
                self.candidates,
                rrf_k=self.rrf_k,
                ef_search=self.ef_search,
                model_id=self.embedder.model_id,
            )
        if self.reranker is None or not hits:
            return [RetrievedChunk.from_hit(hit, None) for hit in hits[: self.top_k]]
        # CPU-bound ONNX inference: in a thread, outside the database transaction.
        scores = await asyncio.to_thread(self.reranker.rerank, query, [hit.text for hit in hits])
        ranked = sorted(
            zip(hits, scores, strict=True), key=lambda pair: (-pair[1], pair[0].chunk_id)
        )
        return [RetrievedChunk.from_hit(hit, score) for hit, score in ranked[: self.top_k]]

    async def _aget_relevant_documents(
        self, query: str, *, run_manager: AsyncCallbackManagerForRetrieverRun
    ) -> list[Document]:
        """retrieve() as LangChain Documents, for M4's graph."""
        documents = []
        for chunk in await self.retrieve(query):
            fields = asdict(chunk)
            documents.append(Document(page_content=fields.pop("text"), metadata=fields))
        return documents

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        """Refused: the API never blocks on a synchronous database call."""
        raise NotImplementedError("ChunkRetriever is async only: use ainvoke")
