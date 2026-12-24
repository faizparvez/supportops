"""The retriever: embed, hybrid search, then rerank or keep the RRF order (AC9, R12, R13, R33).

A fake reranker that reverses the incoming order makes the difference between "on" and "off"
visible: with it on, the candidate RRF ranked last comes first.
"""

from uuid import UUID, uuid4

import psycopg
import pytest
from langchain_core.documents import Document
from sqlalchemy.ext.asyncio import AsyncEngine

from support.embedders import FakeEmbedder, fake_vector
from support.leaks import LeakCounter
from support.rerankers import FakeReranker
from support.settings import make_settings
from support.tenants import FIXTURE_MODEL, TwoTenants, set_tenant
from supportops.auth.dependencies import Principal
from supportops.auth.tokens import Role
from supportops.db.repositories.search import hybrid_search
from supportops.db.session import tenant_session
from supportops.retrieval.models import ModelCache
from supportops.retrieval.retriever import ChunkRetriever, RetrievedChunk

pytestmark = pytest.mark.integration

QUESTION = "How long do refunds take?"
TEXTS = [
    "Refunds take five to seven business days after we receive the return.",
    "Returns are accepted within 30 days of delivery.",
    "Final-sale items can't be refunded.",
    "Standard delivery takes three to five business days.",
    "Express delivery arrives the next business day.",
    "The Courtside Leather sneaker runs half a size small.",
    "Gift cards never expire.",
    "Exchanges are free for a different size.",
]


def vector_text(vector: list[float]) -> str:
    return "[" + ",".join(repr(v) for v in vector) + "]"


def add_chunks(conn: psycopg.Connection, tenant_id: UUID, document_id: UUID) -> set[UUID]:
    """The same eight texts in every tenant, embedded by the fake embedder."""
    ids = set()
    with conn.transaction():
        set_tenant(conn, tenant_id)
        for ordinal, text in enumerate(TEXTS, start=1):
            chunk_id = uuid4()
            conn.execute(
                "INSERT INTO chunks (id, tenant_id, document_id, ordinal, text, embedding,"
                " embedding_model) VALUES (%s, %s, %s, %s, %s, %s::vector, %s)",
                (
                    chunk_id,
                    tenant_id,
                    document_id,
                    ordinal,
                    text,
                    vector_text(fake_vector(text)),
                    FIXTURE_MODEL,
                ),
            )
            ids.add(chunk_id)
    return ids


@pytest.fixture
def chunks(owner_conn: psycopg.Connection, two_tenants: TwoTenants) -> dict[str, set[UUID]]:
    a, b = two_tenants.a, two_tenants.b
    return {
        "a": add_chunks(owner_conn, a.id, a.indexed_document.id)
        | set(a.indexed_document.chunk_ids),
        "b": add_chunks(owner_conn, b.id, b.indexed_document.id)
        | set(b.indexed_document.chunk_ids),
    }


async def build(
    engine: AsyncEngine, tenants: TwoTenants, *, reranker_enabled: bool
) -> tuple[ChunkRetriever, FakeReranker]:
    settings = make_settings(reranker_enabled=reranker_enabled)
    reranker = FakeReranker()
    models = ModelCache(settings, embedder_factory=FakeEmbedder, reranker_factory=lambda: reranker)
    principal = Principal(tenant_id=tenants.a.id, user_id=tenants.a1.id, role=Role.CUSTOMER)
    retriever = await ChunkRetriever.for_principal(principal, engine, models, settings)
    return retriever, reranker


async def rrf_order(engine: AsyncEngine, tenant_id: UUID) -> list[UUID]:
    """What hybrid search alone returns for the question, best first."""
    vector = FakeEmbedder().embed([QUESTION])[0]
    async with tenant_session(engine, tenant_id) as session:
        hits = await hybrid_search(
            session,
            tenant_id,
            QUESTION,
            vector,
            20,
            rrf_k=60,
            ef_search=100,
            model_id=FIXTURE_MODEL,
        )
    return [hit.chunk_id for hit in hits]


# AC9 (on: the reranker's order, its scores kept)
async def test_reranker_on_gives_five_chunks_in_the_rerankers_order(
    app_engine: AsyncEngine,
    two_tenants: TwoTenants,
    chunks: dict[str, set[UUID]],
    leak_counter: LeakCounter,
) -> None:
    retriever, reranker = await build(app_engine, two_tenants, reranker_enabled=True)

    found = await retriever.retrieve(QUESTION)

    candidates = await rrf_order(app_engine, two_tenants.a.id)
    assert [c.chunk_id for c in found] == candidates[::-1][:5]
    assert all(c.rerank_score is not None for c in found)
    assert reranker.calls == 1
    returned = {c.chunk_id for c in found}
    assert leak_counter.record("retriever: rerank on", returned, chunks["b"]) == 0


# AC9 (off: the first five by RRF, no rerank score)
async def test_reranker_off_keeps_the_first_five_by_rrf(
    app_engine: AsyncEngine,
    two_tenants: TwoTenants,
    chunks: dict[str, set[UUID]],
    leak_counter: LeakCounter,
) -> None:
    retriever, reranker = await build(app_engine, two_tenants, reranker_enabled=False)

    found = await retriever.retrieve(QUESTION)

    assert [c.chunk_id for c in found] == (await rrf_order(app_engine, two_tenants.a.id))[:5]
    assert all(c.rerank_score is None for c in found)
    assert reranker.calls == 0
    returned = {c.chunk_id for c in found}
    assert leak_counter.record("retriever: rerank off", returned, chunks["b"]) == 0


# R13 (the tenant comes from the Principal and nowhere else)
async def test_the_tenant_comes_from_the_principal(
    app_engine: AsyncEngine, two_tenants: TwoTenants, chunks: dict[str, set[UUID]]
) -> None:
    retriever, _ = await build(app_engine, two_tenants, reranker_enabled=True)

    found = await retriever.retrieve(QUESTION)

    assert retriever.tenant_id == two_tenants.a.id
    assert {c.chunk_id for c in found} <= chunks["a"]
    assert all(isinstance(c, RetrievedChunk) for c in found)


async def test_sync_retrieval_is_refused(
    app_engine: AsyncEngine, two_tenants: TwoTenants, chunks: dict[str, set[UUID]]
) -> None:
    retriever, _ = await build(app_engine, two_tenants, reranker_enabled=False)

    with pytest.raises(NotImplementedError):
        retriever.invoke(QUESTION)


async def test_ainvoke_returns_langchain_documents(
    app_engine: AsyncEngine, two_tenants: TwoTenants, chunks: dict[str, set[UUID]]
) -> None:
    retriever, _ = await build(app_engine, two_tenants, reranker_enabled=True)

    documents = await retriever.ainvoke(QUESTION)

    assert len(documents) == 5
    assert all(isinstance(d, Document) for d in documents)
    assert documents[0].page_content in TEXTS
    assert documents[0].metadata["chunk_id"] in chunks["a"]
    assert documents[0].metadata["title"] == "Returns and refunds"
    assert documents[0].metadata["rerank_score"] is not None
