"""Deleting expired demo users, and a background task that can't hurt the API
(AC24, AC25, R5, R33, R34).

The task tests that replace the purge need no database, so only the others are integration tests.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from support.api import api_client
from support.counters import reset_rate_counters
from support.graph import save_thread, thread_rows
from support.settings import make_settings
from support.tenants import (
    insert_approval,
    insert_conversation,
    insert_message,
    insert_refund,
    insert_ticket,
    insert_tool_call,
    set_tenant,
    snapshot,
)
from supportops.config import Settings
from supportops.db.engine import Database
from supportops.db.repositories.orders import copy_orders
from supportops.db.repositories.users import create_demo_customer
from supportops.db.session import tenant_session
from supportops.demo import cleanup
from supportops.demo.cleanup import cleanup_loop, purge_expired_demo_users, run_cleanup
from supportops.graph.runner import GraphRunner
from supportops.main import create_app
from supportops.seed.data import PLANLOOM, VELOURA, SampleTenant

SeedDatabase = Callable[..., Awaitable[None]]
TENANTS = (VELOURA, PLANLOOM)


async def add_demo_customer(
    engine: AsyncEngine, tenant: SampleTenant, *, now: datetime, expires_at: datetime
) -> UUID:
    """A demo customer with copies of that tenant's first customer's orders."""
    source = next(user for user in tenant.users if user.role == "customer")
    async with tenant_session(engine, tenant.id) as session:
        user = await create_demo_customer(
            session, tenant.id, ip_hash="c" * 64, now=now, expires_at=expires_at
        )
        copied = await copy_orders(
            session,
            tenant.id,
            source_customer_id=tenant.user_id(source),
            customer_id=user.id,
            shift=timedelta(0),
        )
    assert copied > 0
    return user.id


def all_rows(conn: psycopg.Connection) -> dict[UUID, str]:
    return {id_: row for tenant in TENANTS for id_, row in snapshot(conn, tenant.id).items()}


# AC24 (the snapshots hold every row of both tenants, so "unchanged" covers the demo admin, the
# sample customer, the other tenant and any order or item left behind)
@pytest.mark.integration
async def test_only_expired_demo_users_and_their_orders_go(
    graph_runner: GraphRunner,
    app_engine: AsyncEngine,
    seed_database: SeedDatabase,
    owner_conn: psycopg.Connection,
) -> None:
    await seed_database()
    now = datetime.now(UTC)
    active = await add_demo_customer(
        app_engine, VELOURA, now=now, expires_at=now + timedelta(minutes=1)
    )
    before = all_rows(owner_conn)
    assert active in before
    expired = {
        await add_demo_customer(app_engine, tenant, now=now, expires_at=now - timedelta(seconds=1))
        for tenant in TENANTS
    }
    assert expired <= all_rows(owner_conn).keys()

    assert await purge_expired_demo_users(app_engine, now, graph_runner) == 2

    assert all_rows(owner_conn) == before
    assert await purge_expired_demo_users(app_engine, now, graph_runner) == 0


def add_conversation(conn: psycopg.Connection, tenant: SampleTenant, customer_id: UUID) -> UUID:
    """One conversation with one message for this customer, inserted as the owner."""
    conversation_id = uuid4()
    with conn.transaction():
        set_tenant(conn, tenant.id)
        insert_conversation(
            conn, conversation_id=conversation_id, tenant_id=tenant.id, customer_id=customer_id
        )
        insert_message(
            conn, message_id=uuid4(), tenant_id=tenant.id, conversation_id=conversation_id
        )
    return conversation_id


# Spec 04, AC3 (conversations and messages cascade from the user; the cleanup code is unchanged)
@pytest.mark.integration
async def test_expired_demo_customers_conversations_and_messages_go(
    graph_runner: GraphRunner,
    app_engine: AsyncEngine,
    seed_database: SeedDatabase,
    owner_conn: psycopg.Connection,
) -> None:
    await seed_database()
    now = datetime.now(UTC)
    active = await add_demo_customer(
        app_engine, VELOURA, now=now, expires_at=now + timedelta(minutes=1)
    )
    expired = await add_demo_customer(
        app_engine, VELOURA, now=now, expires_at=now - timedelta(seconds=1)
    )
    kept = add_conversation(owner_conn, VELOURA, active)
    gone = add_conversation(owner_conn, VELOURA, expired)
    before = all_rows(owner_conn)
    assert {kept, gone} <= before.keys()

    assert await purge_expired_demo_users(app_engine, now, graph_runner) == 1

    after = all_rows(owner_conn)
    assert kept in after
    assert gone not in after
    gone_rows = {id_ for id_, row in before.items() if str(gone) in row}
    assert len(gone_rows) == 2, "the conversation and its message"
    assert gone_rows.isdisjoint(after)
    assert {id_ for id_, row in after.items() if str(kept) in row} == {
        id_ for id_, row in before.items() if str(kept) in row
    }


def add_actions(conn: psycopg.Connection, tenant: SampleTenant, customer_id: UUID) -> set[UUID]:
    """A conversation with a refund, its approval, a ticket and a tool call; returns their ids."""
    conversation_id = add_conversation(conn, tenant, customer_id)
    with conn.transaction():
        set_tenant(conn, tenant.id)
        [row] = conn.execute(
            "SELECT id FROM orders WHERE tenant_id = %s AND customer_id = %s LIMIT 1",
            (tenant.id, customer_id),
        ).fetchall()
        refund_id, approval_id, ticket_id, tool_call_id = uuid4(), uuid4(), uuid4(), uuid4()
        insert_refund(
            conn,
            refund_id=refund_id,
            tenant_id=tenant.id,
            conversation_id=conversation_id,
            order_id=row[0],
            customer_id=customer_id,
        )
        insert_approval(
            conn,
            approval_id=approval_id,
            tenant_id=tenant.id,
            conversation_id=conversation_id,
            refund_id=refund_id,
        )
        insert_ticket(
            conn,
            ticket_id=ticket_id,
            tenant_id=tenant.id,
            conversation_id=conversation_id,
            customer_id=customer_id,
        )
        insert_tool_call(
            conn, tool_call_id=tool_call_id, tenant_id=tenant.id, conversation_id=conversation_id
        )
    return {refund_id, approval_id, ticket_id, tool_call_id}


# Spec 06, AC23 (CR3: refunds, approvals, tickets and tool calls cascade from the expired user)
@pytest.mark.integration
async def test_expired_demo_customers_refunds_approvals_tickets_and_tool_calls_go(
    graph_runner: GraphRunner,
    app_engine: AsyncEngine,
    seed_database: SeedDatabase,
    owner_conn: psycopg.Connection,
) -> None:
    await seed_database()
    now = datetime.now(UTC)
    active = await add_demo_customer(
        app_engine, VELOURA, now=now, expires_at=now + timedelta(minutes=1)
    )
    expired = await add_demo_customer(
        app_engine, VELOURA, now=now, expires_at=now - timedelta(seconds=1)
    )
    kept = add_actions(owner_conn, VELOURA, active)
    gone = add_actions(owner_conn, VELOURA, expired)
    before = all_rows(owner_conn)
    assert (kept | gone) <= before.keys()

    assert await purge_expired_demo_users(app_engine, now, graph_runner) == 1

    after = all_rows(owner_conn)
    assert gone.isdisjoint(after), "every action row of the expired customer is gone"
    assert {id_: after[id_] for id_ in kept} == {id_: before[id_] for id_ in kept}


# Spec 06, AC23 (checkpoints hold raw conversation text outside RLS, so they go with the user)
@pytest.mark.integration
async def test_expired_demo_customers_checkpoints_go_and_others_stay(
    app_engine: AsyncEngine,
    seed_database: SeedDatabase,
    owner_conn: psycopg.Connection,
    graph_runner: GraphRunner,
) -> None:
    await seed_database()
    now = datetime.now(UTC)
    active = await add_demo_customer(
        app_engine, VELOURA, now=now, expires_at=now + timedelta(minutes=1)
    )
    expired = await add_demo_customer(
        app_engine, VELOURA, now=now, expires_at=now - timedelta(seconds=1)
    )
    kept, gone = (
        add_conversation(owner_conn, VELOURA, active),
        add_conversation(owner_conn, VELOURA, expired),
    )
    for conversation_id in (kept, gone):
        await save_thread(graph_runner, conversation_id)
    kept_before = thread_rows(owner_conn, kept)
    assert all(kept_before.values()) and all(thread_rows(owner_conn, gone).values())

    assert await purge_expired_demo_users(app_engine, now, graph_runner) == 1

    assert thread_rows(owner_conn, gone) == {
        "checkpoints": 0,
        "checkpoint_blobs": 0,
        "checkpoint_writes": 0,
    }
    assert thread_rows(owner_conn, kept) == kept_before


# Spec 06, AC23 (users go after their checkpoints, so a crash in between loses nothing)
@pytest.mark.integration
async def test_a_crash_after_the_checkpoints_are_deleted_is_finished_by_the_next_run(
    app_engine: AsyncEngine,
    seed_database: SeedDatabase,
    owner_conn: psycopg.Connection,
    graph_runner: GraphRunner,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await seed_database()
    now = datetime.now(UTC)
    expired = await add_demo_customer(
        app_engine, VELOURA, now=now, expires_at=now - timedelta(seconds=1)
    )
    conversation_id = add_conversation(owner_conn, VELOURA, expired)
    await save_thread(graph_runner, conversation_id)
    real = cleanup.delete_expired_demo_users

    async def crash(session: Any, tenant_id: UUID, *, now: datetime) -> int:
        if tenant_id != VELOURA.id:
            return await real(session, tenant_id, now=now)
        raise RuntimeError("forced crash after delete_threads")

    monkeypatch.setattr(cleanup, "delete_expired_demo_users", crash)
    with pytest.raises(RuntimeError, match="1 tenant"):
        await purge_expired_demo_users(app_engine, now, graph_runner)
    assert not any(thread_rows(owner_conn, conversation_id).values()), "checkpoints are gone"
    assert expired in all_rows(owner_conn), "the user is still there to be found again"

    monkeypatch.setattr(cleanup, "delete_expired_demo_users", real)
    assert await purge_expired_demo_users(app_engine, now, graph_runner) == 1

    assert expired not in all_rows(owner_conn)
    assert not any(thread_rows(owner_conn, conversation_id).values())


# Spec 06, AC23 (no runner means checkpoints can't be deleted, so no user is deleted either)
@pytest.mark.integration
async def test_without_a_runner_the_purge_is_skipped_with_a_warning(
    app_engine: AsyncEngine,
    seed_database: SeedDatabase,
    owner_conn: psycopg.Connection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await seed_database()
    now = datetime.now(UTC)
    expired = await add_demo_customer(
        app_engine, VELOURA, now=now, expires_at=now - timedelta(seconds=1)
    )

    with caplog.at_level(logging.WARNING, logger="supportops.demo.cleanup"):
        assert await purge_expired_demo_users(app_engine, now, None) == 0

    assert expired in all_rows(owner_conn)
    assert "checkpoint" in caplog.text.lower()


# CR1 (one tenant's failure is logged and the next tenant is still cleaned; the run still fails)
@pytest.mark.integration
async def test_a_failing_tenant_does_not_stop_the_others(
    graph_runner: GraphRunner,
    app_engine: AsyncEngine,
    seed_database: SeedDatabase,
    owner_conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await seed_database()
    now = datetime.now(UTC)
    expired = {
        tenant.id: await add_demo_customer(
            app_engine, tenant, now=now, expires_at=now - timedelta(seconds=1)
        )
        for tenant in TENANTS
    }
    real = cleanup.delete_expired_demo_users
    seen: list[UUID] = []

    async def first_tenant_fails(session: Any, tenant_id: UUID, *, now: datetime) -> int:
        seen.append(tenant_id)
        if len(seen) == 1:
            raise RuntimeError("forced tenant failure")
        return await real(session, tenant_id, now=now)

    monkeypatch.setattr(cleanup, "delete_expired_demo_users", first_tenant_fails)

    with pytest.raises(RuntimeError, match="1 tenant"):
        await purge_expired_demo_users(app_engine, now, graph_runner)

    assert len(seen) == 2, "the second tenant was still tried"
    rows = all_rows(owner_conn)
    assert expired[seen[0]] in rows, "the failed tenant's transaction rolled back"
    assert expired[seen[1]] not in rows, "the second tenant was cleaned"
    assert "forced tenant failure" in caplog.text
    assert str(seen[0]) in caplog.text


# AC24, CI only (RLS could hide an orphan from the check above; a superuser sees every row)
@pytest.mark.integration
async def test_no_orphans_are_left(
    graph_runner: GraphRunner,
    app_engine: AsyncEngine,
    seed_database: SeedDatabase,
    superuser_engine: AsyncEngine,
) -> None:
    await seed_database()
    now = datetime.now(UTC)
    for tenant in TENANTS:
        await add_demo_customer(app_engine, tenant, now=now, expires_at=now - timedelta(hours=1))

    await purge_expired_demo_users(app_engine, now, graph_runner)

    async with superuser_engine.connect() as conn:
        orders = await conn.exec_driver_sql(
            "SELECT count(*) FROM orders o LEFT JOIN users u ON u.id = o.customer_id"
            " WHERE u.id IS NULL"
        )
        items = await conn.exec_driver_sql(
            "SELECT count(*) FROM order_items i LEFT JOIN orders o ON o.id = i.order_id"
            " WHERE o.id IS NULL"
        )
        assert (orders.scalar_one(), items.scalar_one()) == (0, 0)


# AC25 (through the real lifespan: the first run fails, the API answers, the second run works)
@pytest.mark.integration
async def test_a_failed_run_is_logged_and_retried(
    api_settings: Settings,
    app_engine: AsyncEngine,
    seed_database: SeedDatabase,
    owner_conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await seed_database()
    now = datetime.now(UTC)
    expired = await add_demo_customer(
        app_engine, VELOURA, now=now, expires_at=now - timedelta(hours=1)
    )
    failed, succeeded = asyncio.Event(), asyncio.Event()
    real = purge_expired_demo_users

    async def fail_once(engine: AsyncEngine, now: datetime, runner: GraphRunner | None) -> int:
        if not failed.is_set():
            failed.set()
            raise RuntimeError("forced failure")
        deleted = await real(engine, now, runner)
        succeeded.set()
        return deleted

    monkeypatch.setattr(cleanup, "purge_expired_demo_users", fail_once)
    # model_copy skips validation, which is how the test gets under the 10-minute minimum.
    settings = api_settings.model_copy(update={"cleanup_interval_minutes": 0.02})
    app = create_app(settings)
    async with app.router.lifespan_context(app), api_client(app) as client:
        await asyncio.wait_for(failed.wait(), timeout=10)
        # First ping to remote Neon can exceed the 4 s timeout; CI's local Postgres can't.
        responses = [await client.get("/health")]
        while responses[-1].json()["db"] != "ok" and len(responses) < 5:
            await asyncio.sleep(1)
            responses.append(await client.get("/health"))
        await asyncio.wait_for(succeeded.wait(), timeout=30)

    assert all(response.status_code == 200 for response in responses)
    assert any(response.json()["db"] == "ok" for response in responses)
    assert "forced failure" in caplog.text, "with the traceback"
    assert expired not in all_rows(owner_conn)


# ---------- The task's lifecycle, without a database ----------


class FakeEngine:
    """Stands in for the engine; records when it is closed."""

    def __init__(self, events: list[str]) -> None:
        self.events = events

    async def dispose(self) -> None:
        self.events.append("engine disposed")


def cleanup_tasks() -> list[asyncio.Task[Any]]:
    return [task for task in asyncio.all_tasks() if task.get_name() == "demo-cleanup"]


# AC25, R34 (startup doesn't wait for the purge; shutdown stops it before closing the engine)
async def test_a_hanging_run_blocks_neither_startup_nor_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    started = asyncio.Event()

    async def hang(_engine: object, _now: datetime, _runner: object) -> int:
        started.set()
        try:
            await asyncio.sleep(60)
        finally:
            events.append("cleanup stopped")
        return 0

    monkeypatch.setattr(cleanup, "purge_expired_demo_users", hang)
    app = create_app(make_settings(app_database_url=None))
    app.state.database = Database(engine=FakeEngine(events))  # type: ignore[arg-type]

    async with asyncio.timeout(5):
        async with app.router.lifespan_context(app), api_client(app) as client:
            assert (await client.get("/health")).status_code == 200
            await started.wait()
            assert len(cleanup_tasks()) == 1

    assert events == ["cleanup stopped", "engine disposed"]
    assert cleanup_tasks() == [], "no task left to be destroyed while pending"


# R34
async def test_no_task_without_a_database() -> None:
    app = create_app(make_settings(app_database_url=None))

    async with app.router.lifespan_context(app):
        await asyncio.sleep(0)
        assert cleanup_tasks() == []


# R33 (the first run is at startup, not one interval later: Render may sleep before that)
async def test_the_first_run_is_immediate_and_then_waits(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    runs: list[datetime] = []

    async def record(_engine: object, now: datetime, _runner: object) -> int:
        runs.append(now)
        return 3

    monkeypatch.setattr(cleanup, "purge_expired_demo_users", record)
    with caplog.at_level(logging.INFO, logger="supportops.demo.cleanup"):
        task = asyncio.create_task(
            cleanup_loop(None, timedelta(hours=1), None)  # type: ignore[arg-type]
        )
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert len(runs) == 1
    assert runs[0].tzinfo is not None
    assert "3" in caplog.text


# ---------- Old rate-limit windows (spec 04, AC22, R29) ----------


def add_counter(conn: psycopg.Connection, window: datetime) -> None:
    conn.execute(
        "INSERT INTO rate_counters (scope, key, window_start, count)"
        " VALUES ('chat_ip_day', %s, %s, 1)",
        (f"ip-{window.isoformat()}", window),
    )


def counter_windows(conn: psycopg.Connection) -> set[datetime]:
    return {row[0] for row in conn.execute("SELECT window_start FROM rate_counters")}


@pytest.fixture
def counters(owner_conn: psycopg.Connection) -> Iterator[psycopg.Connection]:
    reset_rate_counters(owner_conn)
    yield owner_conn
    reset_rate_counters(owner_conn)


# AC22
@pytest.mark.integration
async def test_one_run_prunes_windows_older_than_two_days(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    now = datetime(2026, 12, 22, 10, tzinfo=UTC)
    today = datetime(2026, 12, 22, tzinfo=UTC)
    yesterday = today - timedelta(days=1)
    old = today - timedelta(days=3)
    for window in (today, yesterday, old):
        add_counter(counters, window)

    await run_cleanup(app_engine, now, None)

    assert counter_windows(counters) == {today, yesterday}


# R29 (a failing purge doesn't stop the prune)
@pytest.mark.integration
async def test_a_failing_purge_does_not_stop_the_prune(
    app_engine: AsyncEngine,
    counters: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = datetime(2026, 12, 22, 10, tzinfo=UTC)
    add_counter(counters, now - timedelta(days=3))

    async def fail(_engine: object, _now: datetime, _runner: object) -> int:
        raise RuntimeError("forced purge failure")

    monkeypatch.setattr(cleanup, "purge_expired_demo_users", fail)

    await run_cleanup(app_engine, now, None)

    assert counter_windows(counters) == set()
    assert "forced purge failure" in caplog.text


# R29 (a failing prune doesn't stop the purge)
@pytest.mark.integration
async def test_a_failing_prune_does_not_stop_the_purge(
    app_engine: AsyncEngine,
    graph_runner: GraphRunner,
    seed_database: SeedDatabase,
    owner_conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await seed_database()
    now = datetime.now(UTC)
    expired = await add_demo_customer(
        app_engine, VELOURA, now=now, expires_at=now - timedelta(seconds=1)
    )

    async def fail(_session: object, *, before: datetime) -> int:
        raise RuntimeError("forced prune failure")

    monkeypatch.setattr(cleanup, "prune", fail)

    await run_cleanup(app_engine, now, graph_runner)

    assert expired not in all_rows(owner_conn)
    assert "forced prune failure" in caplog.text
