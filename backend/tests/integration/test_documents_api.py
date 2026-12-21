"""POST /documents and GET /documents (spec 03, R7-R12; AC6, AC7, AC8).

Written before the routes (R41). Every refusal is checked to write no rows, because the
checks must all run before the one transaction that inserts the document and its job.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from pydantic import SecretStr

from support.api import api_client, csrf_headers, insert_admin, session_token, use_session
from support.settings import make_settings
from support.tenants import TwoTenants, count_rows, insert_document, set_tenant
from supportops.api.documents import MULTIPART_OVERHEAD_BYTES
from supportops.config import Settings
from supportops.seed.data import PLANLOOM, VELOURA

pytestmark = pytest.mark.integration

MARKDOWN = b"# Returns\n\nRefunds within 30 days.\n"
SMALL_CAP = 100
SeedDatabase = Callable[..., Awaitable[None]]
LIST_KEYS = {
    "id",
    "title",
    "source_type",
    "size_bytes",
    "status",
    "error",
    "chunk_count",
    "created_at",
    "updated_at",
}


async def upload(
    client: AsyncClient,
    filename: str,
    data: bytes,
    *,
    extra: dict[str, str] | None = None,
    csrf: bool = True,
) -> Response:
    headers = await csrf_headers(client) if csrf else {}
    return await client.post(
        "/documents",
        files={"file": (filename, data, "application/octet-stream")},
        data=extra or {},
        headers=headers,
    )


@pytest.fixture
def upload_admin(owner_conn: psycopg.Connection, two_tenants: TwoTenants) -> UUID:
    return insert_admin(owner_conn, two_tenants.a.id, email="up@staff.example", can_upload=True)


@pytest.fixture
async def small_cap_app(app_database_url: SecretStr) -> AsyncIterator[FastAPI]:
    """An app whose upload cap is 100 bytes, so the 413 case needs no 2 MiB body."""
    from supportops.main import create_app

    app = create_app(make_settings(app_database_url=app_database_url, max_upload_bytes=SMALL_CAP))
    yield app
    await app.state.database.engine.dispose()


def rows_of(
    conn: psycopg.Connection, tenant_id: UUID, document_id: UUID
) -> tuple[tuple[UUID, UUID | None], list[str]]:
    """(tenant_id, uploaded_by) of the document, and the statuses of its jobs."""
    with conn.transaction():
        set_tenant(conn, tenant_id)
        document = conn.execute(
            "SELECT tenant_id, uploaded_by FROM documents WHERE id = %s", (document_id,)
        ).fetchone()
        jobs = conn.execute(
            "SELECT status FROM jobs WHERE document_id = %s", (document_id,)
        ).fetchall()
    assert document is not None
    return (document[0], document[1]), [row[0] for row in jobs]


# AC6
async def test_upload_admin_upload_is_queued_with_session_tenant_and_uploader(
    api_app: FastAPI,
    api_settings: Settings,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    upload_admin: UUID,
) -> None:
    a, b = two_tenants.a.id, two_tenants.b.id
    before = count_rows(owner_conn)
    async with api_client(api_app) as client:
        use_session(
            client, session_token(api_settings, role="admin", tenant_id=a, user_id=upload_admin)
        )
        forged = {"tenant_id": str(b), "uploaded_by": str(two_tenants.b1.id)}
        response = await upload(client, "../../docs/Returns policy.md", MARKDOWN, extra=forged)

    assert response.status_code == 202
    body = response.json()
    assert set(body) == {"id", "title", "status"}
    assert body["status"] == "queued"
    assert body["title"] == "Returns policy.md", "the title never keeps a path"
    owner, jobs = rows_of(owner_conn, a, UUID(body["id"]))
    assert owner == (a, upload_admin), "tenant and uploader come from the session only"
    assert jobs == ["queued"]
    after = count_rows(owner_conn)
    assert (after["documents"], after["jobs"]) == (before["documents"] + 1, before["jobs"] + 1)


# AC6 (R10: the same file twice is two documents)
async def test_the_same_file_twice_makes_two_documents(
    api_app: FastAPI,
    api_settings: Settings,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    upload_admin: UUID,
) -> None:
    before = count_rows(owner_conn)["documents"]
    async with api_client(api_app) as client:
        token = session_token(
            api_settings, role="admin", tenant_id=two_tenants.a.id, user_id=upload_admin
        )
        use_session(client, token)
        first = await upload(client, "faq.md", MARKDOWN)
        second = await upload(client, "faq.md", MARKDOWN)

    assert (first.status_code, second.status_code) == (202, 202)
    assert first.json()["id"] != second.json()["id"]
    assert count_rows(owner_conn)["documents"] == before + 2


# AC6
@pytest.mark.parametrize(
    ("who", "expected"),
    [
        pytest.param("admin-without-upload", 403, id="demo-like-admin"),
        pytest.param("customer", 403, id="customer"),
        pytest.param("nobody", 401, id="no-session"),
        pytest.param("upload-admin-without-csrf", 403, id="missing-csrf"),
    ],
)
async def test_refused_uploads_write_nothing(
    who: str,
    expected: int,
    api_app: FastAPI,
    api_settings: Settings,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    upload_admin: UUID,
) -> None:
    a = two_tenants.a.id
    plain_admin = insert_admin(owner_conn, a, email="plain@staff.example", can_upload=False)
    tokens = {
        "admin-without-upload": session_token(
            api_settings, role="admin", tenant_id=a, user_id=plain_admin
        ),
        "customer": session_token(api_settings, tenant_id=a, user_id=two_tenants.a1.id),
        "upload-admin-without-csrf": session_token(
            api_settings, role="admin", tenant_id=a, user_id=upload_admin
        ),
    }
    before = count_rows(owner_conn)
    async with api_client(api_app) as client:
        if who in tokens:
            use_session(client, tokens[who])
        response = await upload(client, "faq.md", MARKDOWN, csrf=who != "upload-admin-without-csrf")

    assert response.status_code == expected
    assert count_rows(owner_conn) == before


# AC6: the demo admin itself (seeded, one click) can't upload
async def test_seeded_demo_admin_cannot_upload(
    api_app: FastAPI, seed_database: SeedDatabase, owner_conn: psycopg.Connection
) -> None:
    await seed_database()
    before = count_rows(owner_conn)
    async with api_client(api_app) as client:
        assert (await client.post("/demo/admin", headers=await csrf_headers(client))).is_success
        response = await upload(client, "faq.md", MARKDOWN)

    assert response.status_code == 403
    assert count_rows(owner_conn) == before


# AC7
@pytest.mark.parametrize(
    ("filename", "data", "expected"),
    [
        pytest.param("notes.txt", b"plain text", 415, id="txt"),
        pytest.param("fake.pdf", b"# not a pdf", 415, id="fake-pdf"),
        pytest.param("bad.md", b"\xff\xfe\xfa", 415, id="invalid-utf8"),
        pytest.param("empty.md", b"", 422, id="empty"),
        pytest.param("big.md", b"#" * (SMALL_CAP + 1), 413, id="over-cap"),
    ],
)
async def test_bad_files_are_refused_and_write_nothing(
    filename: str,
    data: bytes,
    expected: int,
    small_cap_app: FastAPI,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    upload_admin: UUID,
) -> None:
    settings = small_cap_app.state.settings
    before = count_rows(owner_conn)
    async with api_client(small_cap_app) as client:
        token = session_token(
            settings, role="admin", tenant_id=two_tenants.a.id, user_id=upload_admin
        )
        use_session(client, token)
        response = await upload(client, filename, data)

    assert response.status_code == expected
    assert count_rows(owner_conn) == before


# AC7, R9: a body past the router's limit is stopped before the route reads it, so the 413
# comes from FastAPI's body limit, not the route's own "File too large" check.
async def test_a_body_past_the_router_limit_never_reaches_the_route(
    small_cap_app: FastAPI,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    upload_admin: UUID,
) -> None:
    settings = small_cap_app.state.settings
    before = count_rows(owner_conn)
    async with api_client(small_cap_app) as client:
        token = session_token(
            settings, role="admin", tenant_id=two_tenants.a.id, user_id=upload_admin
        )
        use_session(client, token)
        response = await upload(client, "big.md", b"#" * (SMALL_CAP + MULTIPART_OVERHEAD_BYTES))

    assert response.status_code == 413
    assert "File too large" not in response.text, "the route read the body"
    assert count_rows(owner_conn) == before


# AC7: exactly the cap is still accepted
async def test_a_file_of_exactly_the_cap_is_accepted(
    small_cap_app: FastAPI, two_tenants: TwoTenants, upload_admin: UUID
) -> None:
    settings = small_cap_app.state.settings
    async with api_client(small_cap_app) as client:
        token = session_token(
            settings, role="admin", tenant_id=two_tenants.a.id, user_id=upload_admin
        )
        use_session(client, token)
        response = await upload(client, "cap.md", b"#" * SMALL_CAP)

    assert response.status_code == 202


# AC8
async def test_demo_admin_lists_only_veloura_documents(
    api_app: FastAPI, seed_database: SeedDatabase, owner_conn: psycopg.Connection
) -> None:
    await seed_database()
    veloura_doc, planloom_doc = uuid4(), uuid4()
    for tenant_id, document_id in ((VELOURA.id, veloura_doc), (PLANLOOM.id, planloom_doc)):
        with owner_conn.transaction():
            set_tenant(owner_conn, tenant_id)
            insert_document(
                owner_conn, document_id=document_id, tenant_id=tenant_id, status="queued"
            )
    with owner_conn.transaction():
        set_tenant(owner_conn, VELOURA.id)
        veloura_ids = {
            str(row[0])
            for row in owner_conn.execute(
                "SELECT id FROM documents WHERE tenant_id = %s", (VELOURA.id,)
            ).fetchall()
        }

    async with api_client(api_app) as client:
        assert (await client.post("/demo/admin", headers=await csrf_headers(client))).is_success
        response = await client.get("/documents")

    assert response.status_code == 200
    items = response.json()
    listed = {item["id"] for item in items}
    assert str(veloura_doc) in listed
    assert str(planloom_doc) not in listed
    assert listed <= veloura_ids
    for item in items:
        assert set(item) == LIST_KEYS, "never content, hash, chunk text or last_error"


# AC8: newest first, with the chunk count
async def test_list_is_newest_first_with_chunk_counts(
    api_app: FastAPI,
    api_settings: Settings,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    upload_admin: UUID,
) -> None:
    a = two_tenants.a
    async with api_client(api_app) as client:
        use_session(
            client, session_token(api_settings, role="admin", tenant_id=a.id, user_id=upload_admin)
        )
        new = await upload(client, "new.md", MARKDOWN)
        response = await client.get("/documents")

    items = response.json()
    assert items[0]["id"] == new.json()["id"]
    counts = {item["id"]: item["chunk_count"] for item in items}
    assert counts[str(a.indexed_document.id)] == 1
    assert counts[new.json()["id"]] == 0
    assert str(two_tenants.b.indexed_document.id) not in counts


# AC8
@pytest.mark.parametrize(("who", "expected"), [("customer", 403), ("nobody", 401)])
async def test_list_refuses_customers_and_visitors(
    who: str, expected: int, api_app: FastAPI, api_settings: Settings, two_tenants: TwoTenants
) -> None:
    async with api_client(api_app) as client:
        if who == "customer":
            token = session_token(
                api_settings, tenant_id=two_tenants.a.id, user_id=two_tenants.a1.id
            )
            use_session(client, token)
        response = await client.get("/documents")

    assert response.status_code == expected
