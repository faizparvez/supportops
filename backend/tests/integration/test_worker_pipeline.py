"""The pipeline through the worker, with the fake embedder (spec 03; AC9-AC11, AC16, AC17)."""

from uuid import uuid4

import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from support.embedders import FAKE_MODEL_ID, FakeEmbedder
from support.pdfs import blank_pdf, broken_pdf, encrypted_pdf, two_page_pdf
from support.tenants import BAIT_OTHER_MODEL, TwoTenants, insert_chunk, insert_document
from support.worker import (
    MARKDOWN,
    as_tenant,
    assert_no_claimable_jobs,
    chunk_rows,
    document_row,
    job_row,
    make_worker,
    queue_document,
)
from supportops.ingestion import errors

pytestmark = pytest.mark.integration


# AC9
async def test_markdown_reaches_indexed(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    document_id, job_id = queue_document(owner_conn, tenant, content=MARKDOWN)

    assert await make_worker(app_engine).drain() == 1

    assert job_row(owner_conn, tenant, job_id)["status"] == "done"
    document = document_row(owner_conn, tenant, document_id)
    assert (document["status"], document["error"]) == ("indexed", None)
    assert not document["has_content"], "bytes are dropped once indexed"
    assert document["indexed"]
    chunks = chunk_rows(owner_conn, tenant, document_id)
    assert [c["ordinal"] for c in chunks] == list(range(len(chunks)))
    assert [c["metadata"]["headings"] for c in chunks] == [["Returns"], ["Returns", "Final sale"]]
    assert {c["embedding_model"] for c in chunks} == {FAKE_MODEL_ID}
    assert all(len(c["embedding"]) == 384 for c in chunks)


# AC10
async def test_two_page_pdf_records_pages(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    document_id, _ = queue_document(owner_conn, tenant, content=two_page_pdf(), source_type="pdf")

    await make_worker(app_engine).drain()

    assert document_row(owner_conn, tenant, document_id)["status"] == "indexed"
    chunks = chunk_rows(owner_conn, tenant, document_id)
    assert {c["metadata"]["page"] for c in chunks} == {1, 2}


# AC11
@pytest.mark.parametrize(
    ("content", "message"),
    [
        pytest.param(broken_pdf(), errors.COULD_NOT_READ_PDF, id="broken"),
        pytest.param(encrypted_pdf(), errors.ENCRYPTED_PDF, id="encrypted"),
        pytest.param(blank_pdf(), errors.NO_TEXT, id="blank"),
    ],
)
async def test_bad_pdfs_fail_on_the_first_attempt(
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    content: bytes,
    message: str,
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    document_id, job_id = queue_document(owner_conn, tenant, content=content, source_type="pdf")

    assert await make_worker(app_engine).drain() == 1

    job = job_row(owner_conn, tenant, job_id)
    assert (job["status"], job["attempts"], job["last_error"]) == ("failed", 1, message)
    document = document_row(owner_conn, tenant, document_id)
    assert (document["status"], document["error"]) == ("failed", message)
    assert not document["has_content"]
    assert chunk_rows(owner_conn, tenant, document_id) == []


# AC11: the chunk cap is checked before any embedding work.
async def test_over_the_chunk_cap_fails_without_embedding(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    document_id, job_id = queue_document(owner_conn, tenant, content=MARKDOWN)
    embedder = FakeEmbedder()

    await make_worker(app_engine, embedder=embedder, max_chunks_per_document=1).drain()

    assert embedder.calls == 0
    assert job_row(owner_conn, tenant, job_id)["attempts"] == 1
    document = document_row(owner_conn, tenant, document_id)
    assert (document["status"], document["error"]) == ("failed", "Document too large")
    assert chunk_rows(owner_conn, tenant, document_id) == []


# AC11 (R25): Postgres text can't hold NUL, so it is removed before writing.
async def test_text_with_a_nul_character_is_indexed(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    document_id, _ = queue_document(owner_conn, tenant, content=b"# Care\n\nWash\x00 cold.\n")

    await make_worker(app_engine).drain()

    assert document_row(owner_conn, tenant, document_id)["status"] == "indexed"
    assert [c["text"] for c in chunk_rows(owner_conn, tenant, document_id)] == [
        "# Care  \nWash cold."
    ]


# AC16: indexing the same bytes again replaces the chunks instead of adding a second set.
async def test_reindexing_replaces_chunks(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    document_id, _ = queue_document(owner_conn, tenant, content=MARKDOWN)
    worker = make_worker(app_engine)
    await worker.drain()
    first = chunk_rows(owner_conn, tenant, document_id)

    with as_tenant(owner_conn, tenant):
        owner_conn.execute(
            "UPDATE documents SET status = 'queued', content = %s WHERE id = %s",
            (MARKDOWN, document_id),
        )
        owner_conn.execute(
            "INSERT INTO jobs (id, tenant_id, document_id) VALUES (%s, %s, %s)",
            (uuid4(), tenant, document_id),
        )
    assert await worker.drain() == 1

    second = chunk_rows(owner_conn, tenant, document_id)
    assert len(second) == len(first)
    assert [c["ordinal"] for c in second] == list(range(len(second)))
    assert {c["id"] for c in second}.isdisjoint({c["id"] for c in first}), "old set deleted"


# AC17
@pytest.mark.parametrize(
    "embedder",
    [
        pytest.param(FakeEmbedder(model_id="other/model"), id="different-model-id"),
        pytest.param(FakeEmbedder(dimension=383), id="383-length-vectors"),
    ],
)
async def test_model_mismatch_fails_without_writing(
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    embedder: FakeEmbedder,
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    document_id, job_id = queue_document(owner_conn, tenant)

    await make_worker(app_engine, embedder=embedder).drain()

    assert job_row(owner_conn, tenant, job_id)["attempts"] == 1
    document = document_row(owner_conn, tenant, document_id)
    assert (document["status"], document["error"]) == ("failed", errors.MODEL_MISMATCH)
    assert chunk_rows(owner_conn, tenant, document_id) == []


# AC17: a tenant whose index already holds another model's vectors refuses new ones.
async def test_tenant_with_other_model_chunks_refuses_new_ones(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    old_document = uuid4()
    with as_tenant(owner_conn, tenant):
        insert_document(owner_conn, document_id=old_document, tenant_id=tenant, status="indexed")
        insert_chunk(
            owner_conn,
            chunk_id=uuid4(),
            tenant_id=tenant,
            document_id=old_document,
            model=BAIT_OTHER_MODEL,
        )
    document_id, _ = queue_document(owner_conn, tenant)

    await make_worker(app_engine).drain()

    document = document_row(owner_conn, tenant, document_id)
    assert (document["status"], document["error"]) == ("failed", errors.MODEL_MISMATCH)
    assert chunk_rows(owner_conn, tenant, document_id) == []
