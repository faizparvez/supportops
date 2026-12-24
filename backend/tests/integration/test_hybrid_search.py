"""Hybrid search: tenant-scoped vector and OR full-text candidates, fused (AC6, AC7, R7-R11).

Tenant B's chunks are made the nearest to the query on purpose, so a search that forgets its
tenant filter, or an index scan that stops before finding tenant A's rows, shows up here.
"""

import re
from collections.abc import Iterator
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine

from support.leaks import LeakCounter
from support.tenants import CHUNK_TEXT, FIXTURE_MODEL, TwoTenants, set_tenant
from supportops.db.repositories.search import SearchHit, hybrid_search
from supportops.db.session import tenant_session, transaction

pytestmark = pytest.mark.integration

DIMENSION = 384
QUERY = [1.0] + [0.0] * (DIMENSION - 1)


def vector_text(*leading: float) -> str:
    """A 384-dimension vector in pgvector's text form: the given values, then zeros."""
    values = [*leading, *([0.0] * (DIMENSION - len(leading)))]
    return "[" + ",".join(str(v) for v in values) + "]"


def add_chunk(
    conn: psycopg.Connection,
    *,
    tenant_id: UUID,
    document_id: UUID,
    ordinal: int,
    text: str,
    vector: str,
    model: str = FIXTURE_MODEL,
) -> UUID:
    chunk_id = uuid4()
    conn.execute(
        "INSERT INTO chunks (id, tenant_id, document_id, ordinal, text, embedding,"
        " embedding_model) VALUES (%s, %s, %s, %s, %s, %s::vector, %s)",
        (chunk_id, tenant_id, document_id, ordinal, text, vector, model),
    )
    return chunk_id


class World:
    """The two-tenant fixture plus search bait. IDs are kept per tenant for leak checks."""

    def __init__(self, conn: psycopg.Connection, tenants: TwoTenants) -> None:
        a, b = tenants.a, tenants.b
        self.tenant_a, self.tenant_b = a.id, b.id
        self.a_fixture_chunk = a.indexed_document.chunk_ids[0]
        with conn.transaction():
            set_tenant(conn, a.id)
            doc = a.indexed_document.id
            # Near the query, but never as near as tenant B's exact matches.
            self.a_near = [
                add_chunk(
                    conn,
                    tenant_id=a.id,
                    document_id=doc,
                    ordinal=i,
                    text=f"Shipping note number {i}: parcels leave the warehouse daily.",
                    vector=vector_text(1.0, 0.1 * i),
                )
                for i in range(1, 6)
            ]
            # Found only by full text: orthogonal to the query vector.
            self.a_text_only = add_chunk(
                conn,
                tenant_id=a.id,
                document_id=doc,
                ordinal=20,
                text="Giftcards never expire and can be used online.",
                vector=vector_text(0.0, 1.0),
            )
            # Same tenant, same text and the exact query vector, but another embedding model.
            self.a_other_model = add_chunk(
                conn,
                tenant_id=a.id,
                document_id=doc,
                ordinal=21,
                text=CHUNK_TEXT,
                vector=vector_text(1.0),
                model="test/other-384",
            )
        with conn.transaction():
            set_tenant(conn, b.id)
            self.b_chunks = {
                b.indexed_document.chunk_ids[0],
                *(
                    add_chunk(
                        conn,
                        tenant_id=b.id,
                        document_id=b.indexed_document.id,
                        ordinal=i,
                        text=f"{CHUNK_TEXT} Giftcards too, note {i}.",
                        vector=vector_text(1.0),
                    )
                    for i in range(1, 11)
                ),
            }

    @property
    def a_chunks(self) -> set[UUID]:
        return {self.a_fixture_chunk, *self.a_near, self.a_text_only}


@pytest.fixture
def world(owner_conn: psycopg.Connection, two_tenants: TwoTenants) -> World:
    return World(owner_conn, two_tenants)


async def search(engine: AsyncEngine, tenant_id: UUID, text: str, k: int = 5) -> list[SearchHit]:
    async with tenant_session(engine, tenant_id) as session:
        return await hybrid_search(
            session, tenant_id, text, QUERY, k, rrf_k=60, ef_search=100, model_id=FIXTURE_MODEL
        )


@pytest.fixture
def statements(app_engine: AsyncEngine) -> Iterator[list[str]]:
    """Every SQL statement the engine sends, as text."""
    seen: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        seen.append(statement)

    event.listen(app_engine.sync_engine, "before_cursor_execute", record)
    yield seen
    event.remove(app_engine.sync_engine, "before_cursor_execute", record)


# AC6
async def test_tenant_a_gets_k_of_its_own_chunks_although_tenant_b_is_nearer(
    app_engine: AsyncEngine, world: World, leak_counter: LeakCounter
) -> None:
    hits = await search(app_engine, world.tenant_a, "parcels refunds")

    returned = {hit.chunk_id for hit in hits}
    assert leak_counter.record("search: hybrid_search, B nearest", returned, world.b_chunks) == 0
    assert len(hits) == 5
    assert returned <= world.a_chunks


# AC6 (forced RLS alone: the query's own filter names tenant A, but no tenant is set)
async def test_without_a_tenant_the_search_returns_nothing(
    app_engine: AsyncEngine, world: World, leak_counter: LeakCounter
) -> None:
    async with transaction(app_engine) as session:
        hits = await hybrid_search(
            session,
            world.tenant_a,
            CHUNK_TEXT,
            QUERY,
            5,
            rrf_k=60,
            ef_search=100,
            model_id=FIXTURE_MODEL,
        )

    returned = {hit.chunk_id for hit in hits}
    everything = world.a_chunks | world.b_chunks
    assert leak_counter.record("search: hybrid_search, no tenant", returned, everything) == 0
    assert hits == []


# AC6 (R10: vectors from two models are never compared)
async def test_a_chunk_from_another_embedding_model_is_never_returned(
    app_engine: AsyncEngine, world: World
) -> None:
    hits = await search(app_engine, world.tenant_a, CHUNK_TEXT, k=10)

    assert world.a_other_model not in {hit.chunk_id for hit in hits}


# AC6 (R8: both options set for this transaction only; D5: the IDs bound as uuid[])
async def test_search_sets_the_hnsw_options_and_casts_the_ids(
    app_engine: AsyncEngine, world: World, statements: list[str]
) -> None:
    await search(app_engine, world.tenant_a, CHUNK_TEXT)

    assert "SET LOCAL hnsw.iterative_scan = relaxed_order" in statements
    assert "SET LOCAL hnsw.ef_search = 100" in statements
    assert any(re.search(r"ANY\(CAST\(\S+ AS uuid\[\]\)\)", s) for s in statements)


# AC6 (R33: abstention may compare cosines, so full-text-only hits need one too)
async def test_every_hit_has_a_cosine_including_full_text_only_ones(
    app_engine: AsyncEngine, world: World
) -> None:
    hits = await search(app_engine, world.tenant_a, "giftcards", k=3)

    by_id = {hit.chunk_id: hit for hit in hits}
    text_only = by_id[world.a_text_only]
    assert (text_only.vector_rank, text_only.fts_rank) == (None, 1)
    assert text_only.cosine == pytest.approx(0.0, abs=1e-6)
    assert all(isinstance(hit.cosine, float) for hit in hits)
    assert by_id[world.a_near[0]].cosine > 0.9


async def test_hits_carry_the_document_title_text_and_ordinal(
    app_engine: AsyncEngine, world: World, two_tenants: TwoTenants
) -> None:
    hits = await search(app_engine, world.tenant_a, CHUNK_TEXT)

    fixture = next(hit for hit in hits if hit.chunk_id == world.a_fixture_chunk)
    assert fixture.document_id == two_tenants.a.indexed_document.id
    assert fixture.title == "Returns and refunds"
    assert fixture.text == CHUNK_TEXT
    assert fixture.ordinal == 0
    assert [hit.rrf_score for hit in hits] == sorted((hit.rrf_score for hit in hits), reverse=True)


# AC7 (OR semantics: "worn" and "sneakers" are missing, "refund" still matches)
async def test_full_text_matches_any_word_of_the_question(
    app_engine: AsyncEngine, world: World
) -> None:
    hits = await search(app_engine, world.tenant_a, "refund for worn sneakers")

    fixture = next(hit for hit in hits if hit.chunk_id == world.a_fixture_chunk)
    assert fixture.fts_rank is not None


# AC7 (D2: the raw question never reaches a tsquery parser)
@pytest.mark.parametrize(
    ("text", "has_words"),
    [
        ("refund's & (worn | !new):*", True),
        ("\\", False),
        ("'", False),
        ('"', False),
        ("<->", False),
        ("&|!():*", False),
        ("refund \\ 'worn' \"new\" <-> sneaker", True),
    ],
)
async def test_hostile_input_is_safe_and_matches_only_real_words(
    app_engine: AsyncEngine, world: World, text: str, has_words: bool
) -> None:
    hits = await search(app_engine, world.tenant_a, text)

    assert any(hit.fts_rank is not None for hit in hits) is has_words
    assert len(hits) == 5, "the vector side still answers"


# AC7 (an empty tsquery logs a NOTICE, not an error, and matches nothing)
async def test_a_question_of_only_stopwords_has_no_full_text_rows(
    app_engine: AsyncEngine, world: World
) -> None:
    hits = await search(app_engine, world.tenant_a, "what is the")

    assert hits
    assert all(hit.fts_rank is None for hit in hits)
