"""The worker as a task inside the API (spec 03, R13, R16, R17, R23; AC19).

`app.router.lifespan_context(app)` runs startup and shutdown as uvicorn would. The poll interval
is 60 s, so a document indexed within 10 s proves the upload woke the worker.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

import psycopg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from support.api import api_client, csrf_headers, insert_admin, session_token, use_session
from support.settings import make_settings
from support.tenants import TwoTenants
from support.worker import assert_no_claimable_jobs, make_worker
from supportops.jobs.worker import Worker

pytestmark = pytest.mark.integration

WORKER_TASK = "ingestion-worker"
MARKDOWN = b"# Shipping\n\nOrders ship within 2 business days.\n"


def lifespan_app(app_database_url: SecretStr, factory: Any) -> FastAPI:
    from supportops.main import create_app

    settings = make_settings(
        app_database_url=app_database_url, worker_in_process=True, worker_poll_seconds=60
    )
    return create_app(settings, worker_factory=factory)


@asynccontextmanager
async def running(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with app.router.lifespan_context(app), api_client(app) as client:
        yield client


async def upload_and_wait(
    client: AsyncClient, app: FastAPI, tenant_id: UUID, admin_id: UUID
) -> str:
    """Upload as the upload admin, then poll the list until the document is final (10 s max)."""
    settings = app.state.settings
    use_session(
        client, session_token(settings, role="admin", tenant_id=tenant_id, user_id=admin_id)
    )
    response = await client.post(
        "/documents",
        files={"file": ("shipping.md", MARKDOWN, "text/markdown")},
        headers=await csrf_headers(client),
    )
    assert response.status_code == 202
    document_id = response.json()["id"]
    async with asyncio.timeout(10):
        while True:
            listed = {d["id"]: d for d in (await client.get("/documents")).json()}
            status: str = listed[document_id]["status"]
            if status in ("indexed", "failed"):
                return status
            await asyncio.sleep(0.2)


def worker_tasks() -> list[asyncio.Task[Any]]:
    return [t for t in asyncio.all_tasks() if t.get_name() == WORKER_TASK]


# AC19
@pytest.mark.filterwarnings("error::RuntimeWarning")
async def test_an_upload_wakes_the_lifespan_worker(
    app_database_url: SecretStr,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert_no_claimable_jobs(owner_conn)
    admin = insert_admin(owner_conn, two_tenants.a.id, email="up@staff.example", can_upload=True)
    built: list[Worker] = []

    def factory(engine: AsyncEngine) -> Worker:
        built.append(make_worker(engine, worker_poll_seconds=60))
        return built[-1]

    app = lifespan_app(app_database_url, factory)
    caplog.set_level(logging.ERROR, logger="asyncio")
    async with running(app) as client:
        assert app.state.worker is built[0]
        assert len(worker_tasks()) == 1
        assert await upload_and_wait(client, app, two_tenants.a.id, admin) == "indexed"

    assert len(built) == 1
    assert worker_tasks() == [], "shutdown cancelled and awaited the worker task"
    assert "Task was destroyed but it is pending" not in caplog.text


# AC19 (R17): a crash in one poll doesn't kill the worker
async def test_a_failing_first_poll_does_not_stop_later_jobs(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    assert_no_claimable_jobs(owner_conn)
    admin = insert_admin(owner_conn, two_tenants.a.id, email="up@staff.example", can_upload=True)

    def factory(engine: AsyncEngine) -> Worker:
        worker = make_worker(engine, worker_poll_seconds=60)
        real_run_once = worker.run_once
        calls = 0

        async def first_call_raises() -> bool:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("Neon unreachable")
            return await real_run_once()

        worker.run_once = first_call_raises  # type: ignore[method-assign]
        return worker

    app = lifespan_app(app_database_url, factory)
    async with running(app) as client:
        assert await upload_and_wait(client, app, two_tenants.a.id, admin) == "indexed"
