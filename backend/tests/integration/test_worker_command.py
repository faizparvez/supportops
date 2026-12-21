"""`python -m supportops.jobs --drain` processes every claimable job and exits 0 (spec 03, AC20).

A sync test: main() runs its own event loop with asyncio.run().
"""

import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from support.tenants import TwoTenants
from support.worker import assert_no_claimable_jobs, document_row, make_worker, queue_document
from supportops.config import Settings
from supportops.jobs.__main__ import main
from supportops.jobs.worker import Worker

pytestmark = pytest.mark.integration


def test_drain_processes_every_job_and_exits_0(
    api_settings: Settings, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    assert_no_claimable_jobs(owner_conn)
    document_a, _ = queue_document(owner_conn, two_tenants.a.id)
    document_b, _ = queue_document(owner_conn, two_tenants.b.id)
    engines: list[AsyncEngine] = []

    def fake_worker(engine: AsyncEngine) -> Worker:
        engines.append(engine)
        return make_worker(engine)

    assert main(["--drain"], api_settings, worker_factory=fake_worker) == 0

    assert len(engines) == 1
    assert_no_claimable_jobs(owner_conn)
    assert document_row(owner_conn, two_tenants.a.id, document_a)["status"] == "indexed"
    assert document_row(owner_conn, two_tenants.b.id, document_b)["status"] == "indexed"
