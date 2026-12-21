"""The ingestion schema's indexes and the one-active-job rule (spec 03, AC5)."""

from uuid import uuid4

import psycopg
import pytest
from psycopg import errors

from support.tenants import TwoTenants, insert_job, set_tenant

pytestmark = pytest.mark.integration


def index_definitions(conn: psycopg.Connection) -> dict[str, str]:
    rows = conn.execute(
        "SELECT indexname, indexdef FROM pg_indexes"
        " WHERE schemaname = 'public' AND tablename = 'chunks'"
    )
    return dict(rows.fetchall())


# AC5 (HNSW with cosine distance, as M3's retrieval queries with <=>)
def test_chunks_have_an_hnsw_cosine_index(owner_conn: psycopg.Connection) -> None:
    definition = index_definitions(owner_conn)["ix_chunks_embedding_hnsw"]

    assert "USING hnsw (embedding vector_cosine_ops)" in definition


# AC5
def test_chunks_have_a_gin_index_on_tsv(owner_conn: psycopg.Connection) -> None:
    definition = index_definitions(owner_conn)["ix_chunks_tsv"]

    assert "USING gin (tsv)" in definition


# AC5 (English stemming: the query word "refund" matches the chunk's "Refunds")
def test_full_text_search_finds_the_refunds_chunk(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    with app_conn.transaction():
        set_tenant(app_conn, two_tenants.a.id)
        rows = app_conn.execute(
            "SELECT id FROM chunks WHERE tsv @@ plainto_tsquery('english', 'refund')"
        )
        found = {row[0] for row in rows}

    assert found == set(two_tenants.a.indexed_document.chunk_ids)


# AC5 (the partial unique index: a second queued job for one document is refused)
def test_second_active_job_for_a_document_is_refused(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    a = two_tenants.a
    document_id = a.indexed_document.id
    with app_conn.transaction(force_rollback=True):
        set_tenant(app_conn, a.id)
        insert_job(
            app_conn, job_id=uuid4(), tenant_id=a.id, document_id=document_id, status="queued"
        )
        with (
            pytest.raises(errors.UniqueViolation, match="uq_jobs_one_active"),
            app_conn.transaction(),  # a savepoint, so the outer transaction survives the error
        ):
            insert_job(
                app_conn,
                job_id=uuid4(),
                tenant_id=a.id,
                document_id=document_id,
                status="processing",
            )


# AC5 (finished jobs don't count: a document can be re-queued after it was indexed)
def test_finished_jobs_do_not_block_a_new_one(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    a = two_tenants.a
    with app_conn.transaction(force_rollback=True):
        set_tenant(app_conn, a.id)
        for status in ("done", "failed", "queued"):
            insert_job(
                app_conn,
                job_id=uuid4(),
                tenant_id=a.id,
                document_id=a.indexed_document.id,
                status=status,
            )
