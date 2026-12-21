"""Seed documents: written like uploads, indexed by the worker, idempotent on reseed
(spec 03, R32-R34; AC23). The worker uses the fake embedder.
"""

import os
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import psycopg
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from support.tenants import count_rows, empty_database, set_tenant
from support.worker import make_worker
from supportops.db.engine import build_engine
from supportops.seed.data import PLANLOOM, TENANTS, VELOURA, SampleTenant
from supportops.seed.seeder import seed

pytestmark = pytest.mark.integration

PASSWORD = "seeded-admin-password-123"  # noqa: S105
ALL_DOCUMENTS = [(t, d) for t in TENANTS for d in t.documents]


async def run_seed(database_url: SecretStr, tenants: tuple[SampleTenant, ...] = TENANTS) -> None:
    engine = build_engine(database_url.get_secret_value())
    try:
        await seed(engine, admin_password=PASSWORD, now=datetime.now(UTC), tenants=tenants)
    finally:
        await engine.dispose()


def documents_of(conn: psycopg.Connection) -> dict[UUID, tuple[str, int]]:
    """Every seed document's (status, number of jobs)."""
    found: dict[UUID, tuple[str, int]] = {}
    for tenant in TENANTS:
        with conn.transaction():
            set_tenant(conn, tenant.id)
            rows = conn.execute(
                "SELECT d.id, d.status, (SELECT count(*) FROM jobs j WHERE j.document_id = d.id)"
                " FROM documents d WHERE d.tenant_id = %s",
                (tenant.id,),
            ).fetchall()
        found.update({row[0]: (row[1], row[2]) for row in rows})
    return found


def chunk_ids(conn: psycopg.Connection, tenant: SampleTenant, document_id: UUID) -> set[UUID]:
    with conn.transaction():
        set_tenant(conn, tenant.id)
        rows = conn.execute(
            "SELECT id FROM chunks WHERE tenant_id = %s AND document_id = %s",
            (tenant.id, document_id),
        ).fetchall()
    return {row[0] for row in rows}


def all_chunk_ids(conn: psycopg.Connection) -> dict[UUID, set[UUID]]:
    return {t.document_id(d): chunk_ids(conn, t, t.document_id(d)) for t, d in ALL_DOCUMENTS}


@pytest.fixture
async def seeded_and_drained(
    database_url: SecretStr, owner_conn: psycopg.Connection, app_engine: AsyncEngine
) -> None:
    empty_database(owner_conn)
    await run_seed(database_url)
    assert await make_worker(app_engine).drain() == len(ALL_DOCUMENTS)


# AC23
@pytest.mark.usefixtures("seeded_and_drained")
async def test_seed_and_drain_indexes_every_document(
    database_url: SecretStr, owner_conn: psycopg.Connection, app_engine: AsyncEngine
) -> None:
    documents = documents_of(owner_conn)
    assert set(documents) == {t.document_id(d) for t, d in ALL_DOCUMENTS}
    assert {status for status, _ in documents.values()} == {"indexed"}
    assert len(VELOURA.documents) == 5 and len(PLANLOOM.documents) == 1
    before = all_chunk_ids(owner_conn)
    assert all(before.values()), "every document has chunks"
    assert 0 < count_rows(owner_conn)["chunks"] <= 300

    await run_seed(database_url)

    assert count_rows(owner_conn)["jobs"] == len(ALL_DOCUMENTS), "reseeding adds no job"
    assert await make_worker(app_engine).drain() == 0
    assert all_chunk_ids(owner_conn) == before, "indexed and unchanged: left alone"


# AC23: only the changed document is re-queued, and the drain replaces its chunks
@pytest.mark.usefixtures("seeded_and_drained")
async def test_a_changed_document_is_requeued_alone(
    database_url: SecretStr, owner_conn: psycopg.Connection, app_engine: AsyncEngine
) -> None:
    before = all_chunk_ids(owner_conn)
    faq = next(d for d in VELOURA.documents if d.key == "faq")
    changed_faq = replace(faq, filename="shipping.md")  # same key and ID, different bytes
    changed = replace(
        VELOURA, documents=tuple(changed_faq if d is faq else d for d in VELOURA.documents)
    )

    await run_seed(database_url, tenants=(changed, PLANLOOM))

    documents = documents_of(owner_conn)
    faq_id = VELOURA.document_id(faq)
    assert documents[faq_id] == ("queued", 2)
    assert [doc for doc, (status, _) in documents.items() if status == "queued"] == [faq_id]

    assert await make_worker(app_engine).drain() == 1
    after = all_chunk_ids(owner_conn)
    assert after[faq_id] and after[faq_id].isdisjoint(before[faq_id])
    assert {k: v for k, v in after.items() if k != faq_id} == {
        k: v for k, v in before.items() if k != faq_id
    }


# AC23 (R34, Q1): reseeding is how a failed seed document is retried
@pytest.mark.usefixtures("seeded_and_drained")
async def test_a_failed_document_is_requeued(
    database_url: SecretStr, owner_conn: psycopg.Connection, app_engine: AsyncEngine
) -> None:
    care = next(d for d in VELOURA.documents if d.key == "care-guide")
    care_id = VELOURA.document_id(care)
    with owner_conn.transaction():
        set_tenant(owner_conn, VELOURA.id)
        owner_conn.execute(
            "UPDATE documents SET status = 'failed', error = 'Document too large' WHERE id = %s",
            (care_id,),
        )

    await run_seed(database_url)

    assert documents_of(owner_conn)[care_id] == ("queued", 2)
    assert await make_worker(app_engine).drain() == 1
    assert documents_of(owner_conn)[care_id][0] == "indexed"


# AC23 (R34): a document with an active job is left alone
async def test_a_document_with_an_active_job_is_left_alone(
    database_url: SecretStr, owner_conn: psycopg.Connection
) -> None:
    empty_database(owner_conn)
    await run_seed(database_url)
    first = documents_of(owner_conn)

    await run_seed(database_url)

    assert documents_of(owner_conn) == first
    assert {jobs for _, jobs in first.values()} == {1}


# R33: seeding never loads the embedding model
def test_the_seeder_never_imports_the_embedder() -> None:
    code = (
        "import sys\n"
        "import supportops.seed.__main__\n"
        "print(','.join(m for m in ('fastembed', 'supportops.retrieval.embedder',"
        " 'supportops.jobs.worker') if m in sys.modules))\n"
    )
    result = subprocess.run(  # noqa: S603 - fixed argv: this interpreter and a constant script
        [sys.executable, "-c", code],
        env=dict(os.environ),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ""
