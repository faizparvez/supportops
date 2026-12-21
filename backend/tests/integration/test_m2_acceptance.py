"""Acceptance gaps for spec 03 (M2 slim): failures as the admin sees them through GET /documents.

The worker tests check `documents.error` on the row; these go end to end (upload, worker,
list) and check the API shows only the fixed message, never exception text or `last_error`.

# AC8: test_indexed_upload_is_listed_with_its_chunk_count_and_no_chunk_text
# AC9: test_indexed_upload_is_listed_with_its_chunk_count_and_no_chunk_text
# AC11: test_unreadable_pdf_upload_lists_its_fixed_message_only
# AC13: test_retries_exhausted_upload_lists_generic_message_without_exception_text,
#       test_expired_lease_at_max_attempts_lists_did_not_finish_message
"""

from collections.abc import Callable
from typing import Any
from uuid import UUID

import psycopg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncEngine

from support.api import api_client, csrf_headers, insert_admin, session_token, use_session
from support.embedders import FakeEmbedder
from support.pdfs import blank_pdf, broken_pdf, encrypted_pdf
from support.tenants import TwoTenants
from support.worker import (
    as_tenant,
    assert_no_claimable_jobs,
    expire_lease,
    make_worker,
    queue_document,
)
from supportops.config import Settings

pytestmark = pytest.mark.integration

INTERNAL_DETAIL = "zq-internal-detail /srv/models/onnx at 0xdeadbeef"
CHUNK_PHRASE = "Velvet-lined shoeboxes ship separately from the order"
MARKDOWN = f"# Packaging\n\n{CHUNK_PHRASE}.\n".encode()


@pytest.fixture
def upload_admin(owner_conn: psycopg.Connection, two_tenants: TwoTenants) -> UUID:
    return insert_admin(
        owner_conn, two_tenants.a.id, email="m2-acceptance@staff.example", can_upload=True
    )


def sign_in(client: AsyncClient, settings: Settings, tenant_id: UUID, user_id: UUID) -> None:
    token = session_token(settings, role="admin", tenant_id=tenant_id, user_id=user_id)
    use_session(client, token)


async def upload(client: AsyncClient, filename: str, data: bytes) -> UUID:
    response = await client.post(
        "/documents",
        files={"file": (filename, data, "application/octet-stream")},
        headers=await csrf_headers(client),
    )
    assert response.status_code == 202, response.text
    return UUID(response.json()["id"])


def listed(response: Response, document_id: UUID) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    matches = [item for item in response.json() if item["id"] == str(document_id)]
    assert len(matches) == 1, "the document is listed exactly once"
    return matches[0]


def last_errors(conn: psycopg.Connection, tenant_id: UUID, document_id: UUID) -> list[str]:
    """Every non-empty jobs.last_error for the document: text that must never reach the API."""
    with as_tenant(conn, tenant_id):
        rows = conn.execute(
            "SELECT last_error FROM jobs WHERE document_id = %s AND last_error IS NOT NULL",
            (document_id,),
        ).fetchall()
    return [row[0] for row in rows if row[0]]


def chunk_texts(conn: psycopg.Connection, tenant_id: UUID, document_id: UUID) -> list[str]:
    with as_tenant(conn, tenant_id):
        rows = conn.execute(
            "SELECT text FROM chunks WHERE document_id = %s", (document_id,)
        ).fetchall()
    return [row[0] for row in rows]


# AC13: an always-failing embedder exhausts the retries; the list shows only the generic message.
async def test_retries_exhausted_upload_lists_generic_message_without_exception_text(
    api_app: FastAPI,
    api_settings: Settings,
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    upload_admin: UUID,
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    async with api_client(api_app) as client:
        sign_in(client, api_settings, tenant, upload_admin)
        document_id = await upload(client, "packaging.md", MARKDOWN)

        failing = FakeEmbedder(error=RuntimeError(INTERNAL_DETAIL))
        await make_worker(app_engine, embedder=failing).drain()

        response = await client.get("/documents")

    item = listed(response, document_id)
    assert item["status"] == "failed"
    assert item["error"] == "Indexing failed after 3 attempts", "default max_attempts is 3"
    assert item["chunk_count"] == 0
    assert INTERNAL_DETAIL not in response.text, "exception text must never reach the API"
    assert "RuntimeError" not in response.text, "the exception type stays in jobs.last_error"
    stored = last_errors(owner_conn, tenant, document_id)
    assert stored, "the worker records the exception in jobs.last_error"
    for text in stored:
        assert text not in response.text, "jobs.last_error is never returned"


# AC13: a lease that expires at max_attempts shows the "did not finish" message in the list.
async def test_expired_lease_at_max_attempts_lists_did_not_finish_message(
    api_app: FastAPI,
    api_settings: Settings,
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    upload_admin: UUID,
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    document_id, job_id = queue_document(owner_conn, tenant, max_attempts=2)
    worker = make_worker(app_engine)
    for _ in range(2):
        assert await worker.claim() is not None
        expire_lease(owner_conn, tenant, job_id)
        assert await worker.expire_leases() == 1

    async with api_client(api_app) as client:
        sign_in(client, api_settings, tenant, upload_admin)
        response = await client.get("/documents")

    item = listed(response, document_id)
    assert item["status"] == "failed"
    assert item["error"] == "Indexing did not finish after 2 attempts"


# AC11: unreadable PDFs fail at once, and the list shows only the spec's fixed message.
@pytest.mark.parametrize(
    ("make_pdf", "message"),
    [
        pytest.param(broken_pdf, "Could not read this PDF", id="broken"),
        pytest.param(encrypted_pdf, "Encrypted PDFs aren't supported", id="encrypted"),
        pytest.param(blank_pdf, "No extractable text: scanned PDFs aren't supported", id="no-text"),
    ],
)
async def test_unreadable_pdf_upload_lists_its_fixed_message_only(
    make_pdf: Callable[[], bytes],
    message: str,
    api_app: FastAPI,
    api_settings: Settings,
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    upload_admin: UUID,
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    embedder = FakeEmbedder()
    async with api_client(api_app) as client:
        sign_in(client, api_settings, tenant, upload_admin)
        document_id = await upload(client, "policy.pdf", make_pdf())
        assert await make_worker(app_engine, embedder=embedder).drain() == 1, "no retry"
        response = await client.get("/documents")

    item = listed(response, document_id)
    assert (item["status"], item["chunk_count"]) == ("failed", 0)
    assert item["error"] == message
    # R22 lets the worker store the same fixed text in jobs.last_error, so a substring
    # search would match documents.error. What matters is that the field is never exposed.
    assert "last_error" not in item, "jobs.last_error is never returned"
    assert embedder.calls == 0, "a document error stops before embedding"


# AC8, AC9: an upload indexed by the worker is listed as indexed, counted, and without chunk text.
async def test_indexed_upload_is_listed_with_its_chunk_count_and_no_chunk_text(
    api_app: FastAPI,
    api_settings: Settings,
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    upload_admin: UUID,
) -> None:
    assert_no_claimable_jobs(owner_conn)
    tenant = two_tenants.a.id
    async with api_client(api_app) as client:
        sign_in(client, api_settings, tenant, upload_admin)
        document_id = await upload(client, "packaging.md", MARKDOWN)
        assert await make_worker(app_engine).drain() == 1
        response = await client.get("/documents")

    item = listed(response, document_id)
    texts = chunk_texts(owner_conn, tenant, document_id)
    assert texts, "the worker wrote chunks"
    assert (item["status"], item["error"]) == ("indexed", None)
    assert item["chunk_count"] == len(texts)
    assert CHUNK_PHRASE not in response.text, "chunk text is never listed"
