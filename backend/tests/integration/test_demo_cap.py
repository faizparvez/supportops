"""The per-IP cap on demo customers (AC22, AC23, R30-R32)."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from fastapi import FastAPI
from httpx import Response
from sqlalchemy.ext.asyncio import AsyncEngine

from support.api import api_client, csrf_headers
from support.tenants import count_rows, snapshot
from supportops.config import Settings
from supportops.demo.login import DemoCapReached, create_demo_session_user
from supportops.main import create_app
from supportops.seed.data import VELOURA

pytestmark = pytest.mark.integration

CAP = 2
IP, OTHER_IP = "203.0.113.7", "203.0.113.8"
SeedDatabase = Callable[..., Awaitable[None]]


@asynccontextmanager
async def capped_app(settings: Settings, *, proxies: int = 0) -> AsyncIterator[FastAPI]:
    app = create_app(
        settings.model_copy(update={"demo_customers_per_hour": CAP, "trusted_proxy_count": proxies})
    )
    yield app
    await app.state.database.engine.dispose()


async def visit(app: FastAPI, ip: str = IP, forwarded: str | None = None) -> Response:
    """A new browser at this address clicks "Try as customer"."""
    async with api_client(app, client_ip=ip) as client:
        headers = await csrf_headers(client)
        if forwarded is not None:
            headers["X-Forwarded-For"] = forwarded
        return await client.post("/demo/customer", headers=headers)


# AC22 (the last step uses a new app instance: the count is in the database, not in memory)
async def test_one_more_than_the_cap_is_refused(
    api_settings: Settings, seed_database: SeedDatabase, owner_conn: psycopg.Connection
) -> None:
    await seed_database()
    async with capped_app(api_settings) as app:
        assert [(await visit(app)).status_code for _ in range(CAP)] == [201] * CAP
        before = count_rows(owner_conn)

        refused = await visit(app)

        assert refused.status_code == 429
        assert 0 < int(refused.headers["Retry-After"]) <= 3600
        assert "set-cookie" not in refused.headers
        assert count_rows(owner_conn) == before
        assert (await visit(app, OTHER_IP)).status_code == 201
    async with capped_app(api_settings) as restarted:
        assert (await visit(restarted)).status_code == 429


# AC22 (without the lock, all of them would count zero earlier sign-ups and get in)
async def test_simultaneous_requests_cannot_pass_the_cap(
    api_settings: Settings, seed_database: SeedDatabase, owner_conn: psycopg.Connection
) -> None:
    await seed_database()
    before = count_rows(owner_conn)["users"]
    async with capped_app(api_settings) as app:
        responses = await asyncio.gather(*(visit(app) for _ in range(CAP + 5)))

    assert sorted(r.status_code for r in responses) == [201] * CAP + [429] * 5
    assert count_rows(owner_conn)["users"] == before + CAP


# AC23
async def test_without_proxies_a_forged_header_does_not_help(
    api_settings: Settings, seed_database: SeedDatabase
) -> None:
    await seed_database()
    async with capped_app(api_settings) as app:
        codes = [(await visit(app, forwarded=f"198.51.100.{n}")).status_code for n in range(3)]

    assert codes == [201, 201, 429]


# AC23 (behind one proxy every request has the proxy's socket address)
async def test_behind_a_proxy_only_the_rightmost_entry_counts(
    api_settings: Settings, seed_database: SeedDatabase
) -> None:
    await seed_database()
    async with capped_app(api_settings, proxies=1) as app:
        codes = [
            (await visit(app, forwarded=f"10.9.8.{n}, 198.51.100.1")).status_code for n in range(3)
        ]
        other_client = await visit(app, forwarded="10.9.8.0, 198.51.100.2")

    assert codes == [201, 201, 429]
    assert other_client.status_code == 201


# AC23, R31
async def test_the_raw_ip_is_never_stored_or_logged(
    api_settings: Settings,
    seed_database: SeedDatabase,
    owner_conn: psycopg.Connection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await seed_database()
    forwarded = "198.51.100.77"
    with caplog.at_level(logging.DEBUG):
        async with capped_app(api_settings, proxies=1) as app:
            codes = [(await visit(app, forwarded=forwarded)).status_code for _ in range(CAP + 1)]

    assert codes == [201, 201, 429]
    stored = "".join(snapshot(owner_conn, VELOURA.id).values())
    assert "demo-" in stored, "the scan sees the new demo customers"
    assert "cap" in caplog.text.lower(), "the refusal is logged"
    for address in (IP, forwarded):
        assert address not in stored
        assert address not in caplog.text


# R30 (a fixed clock, to check the sliding hour and Retry-After exactly)
async def test_the_window_slides(app_engine: AsyncEngine, seed_database: SeedDatabase) -> None:
    await seed_database()
    start = datetime.now(UTC)

    async def sign_up(minutes: float) -> None:
        now = start + timedelta(minutes=minutes)
        await create_demo_session_user(app_engine, ip_hash="b" * 64, cap=CAP, now=now)

    await sign_up(0)
    await sign_up(20)
    with pytest.raises(DemoCapReached) as caught:
        await sign_up(45)
    assert caught.value.retry_after == 15 * 60, "until the oldest of the two is an hour old"

    await sign_up(60)
    with pytest.raises(DemoCapReached) as caught:
        await sign_up(61)
    assert caught.value.retry_after == 19 * 60
