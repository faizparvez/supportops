"""One worker serves every tenant, and each chunk lands in its document's tenant (spec 03, AC18).

Written before the worker (R41).
"""

import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from support.tenants import TwoTenants
from support.worker import (
    assert_no_claimable_jobs,
    chunk_rows,
    document_row,
    make_worker,
    queue_document,
)

pytestmark = pytest.mark.integration


async def test_one_drain_indexes_every_tenant_into_its_own_rows(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    assert_no_claimable_jobs(owner_conn)
    a, b = two_tenants.a.id, two_tenants.b.id
    queued = {
        a: [queue_document(owner_conn, a)[0] for _ in range(2)],
        b: [queue_document(owner_conn, b)[0] for _ in range(2)],
    }

    assert await make_worker(app_engine).drain() == 4

    for tenant, other in ((a, b), (b, a)):
        for document_id in queued[tenant]:
            assert document_row(owner_conn, tenant, document_id)["status"] == "indexed"
            chunks = chunk_rows(owner_conn, tenant, document_id)
            assert chunks
            # chunk_rows doesn't filter by tenant (and Neon's owner bypasses RLS), so a chunk
            # written under the wrong tenant would show up here with that tenant's ID.
            assert {chunk["tenant_id"] for chunk in chunks} == {tenant}
            assert document_row(owner_conn, other, document_id) is None
    assert_no_claimable_jobs(owner_conn)
