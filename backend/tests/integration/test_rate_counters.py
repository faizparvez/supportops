"""The one atomic upsert behind every limit, and its release, settle, give-back and prune
(spec 04, R24, R25)."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from support.counters import CounterRow, read_counter, reset_rate_counters
from supportops.db.session import transaction
from supportops.ratelimit.counters import (
    give_back,
    prune,
    release_tokens,
    settle_tokens,
    try_increment,
)

pytestmark = pytest.mark.integration

WINDOW = datetime(2026, 12, 22, tzinfo=UTC)
SCOPE = "llm_model_day"
KEY = "groq:test-model"


@pytest.fixture
def counters(owner_conn: psycopg.Connection) -> Iterator[psycopg.Connection]:
    """An empty rate_counters table; the owner connection reads it back."""
    reset_rate_counters(owner_conn)
    yield owner_conn
    reset_rate_counters(owner_conn)


def row(
    conn: psycopg.Connection, *, key: str = KEY, window: datetime = WINDOW
) -> CounterRow | None:
    return read_counter(conn, scope=SCOPE, key=key, window=window)


async def increment(engine: AsyncEngine, **kwargs: object) -> bool:
    values: dict[str, object] = {"scope": SCOPE, "key": KEY, "window": WINDOW, "max_count": 10}
    values.update(kwargs)
    async with transaction(engine) as session:
        return await try_increment(session, **values)  # type: ignore[arg-type]


async def test_first_increment_inserts_the_row(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    assert await increment(app_engine, tokens=100, max_tokens=1000)

    assert row(counters) == CounterRow(count=1, tokens_reserved=100, tokens_used=0)


async def test_refused_at_max_count_with_no_change(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    for _ in range(3):
        assert await increment(app_engine, max_count=3, tokens=10, max_tokens=1000)

    assert not await increment(app_engine, max_count=3, tokens=10, max_tokens=1000)

    assert row(counters) == CounterRow(count=3, tokens_reserved=30, tokens_used=0)


async def test_refused_at_max_tokens_with_no_change(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    assert await increment(app_engine, tokens=600, max_tokens=1000)

    assert not await increment(app_engine, tokens=500, max_tokens=1000)

    assert row(counters) == CounterRow(count=1, tokens_reserved=600, tokens_used=0)


async def test_used_tokens_count_against_max_tokens(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    assert await increment(app_engine, tokens=600, max_tokens=1000)
    async with transaction(app_engine) as session:
        await settle_tokens(session, scope=SCOPE, key=KEY, window=WINDOW, reserved=600, used=700)

    assert not await increment(app_engine, tokens=301, max_tokens=1000)
    assert await increment(app_engine, tokens=300, max_tokens=1000)


async def test_first_insert_honours_max_count_below_one(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    assert not await increment(app_engine, max_count=0)

    assert row(counters) is None


async def test_first_insert_honours_max_tokens(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    assert not await increment(app_engine, tokens=1001, max_tokens=1000)

    assert row(counters) is None


async def test_without_max_tokens_only_the_count_limits(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    assert await increment(app_engine, max_count=2, tokens=10**9)
    assert await increment(app_engine, max_count=2, tokens=10**9)
    assert not await increment(app_engine, max_count=2)


async def test_concurrent_increments_never_overshoot(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    results = await asyncio.gather(*(increment(app_engine, max_count=10) for _ in range(20)))

    assert results.count(True) == 10
    assert row(counters) == CounterRow(count=10, tokens_reserved=0, tokens_used=0)


async def test_windows_and_keys_are_separate(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    assert await increment(app_engine, max_count=1)
    assert not await increment(app_engine, max_count=1)

    assert await increment(app_engine, max_count=1, key="groq:other-model")
    assert await increment(app_engine, max_count=1, window=WINDOW + timedelta(days=1))


async def test_release_returns_tokens_and_keeps_the_count(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    assert await increment(app_engine, tokens=400, max_tokens=1000)

    async with transaction(app_engine) as session:
        await release_tokens(session, scope=SCOPE, key=KEY, window=WINDOW, tokens=400)

    assert row(counters) == CounterRow(count=1, tokens_reserved=0, tokens_used=0)


async def test_settle_moves_the_reservation_to_used(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    assert await increment(app_engine, tokens=400, max_tokens=1000)
    assert await increment(app_engine, tokens=300, max_tokens=1000)

    async with transaction(app_engine) as session:
        await settle_tokens(session, scope=SCOPE, key=KEY, window=WINDOW, reserved=400, used=250)

    assert row(counters) == CounterRow(count=2, tokens_reserved=300, tokens_used=250)


async def test_a_double_release_hits_the_check(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    assert await increment(app_engine, tokens=400, max_tokens=1000)
    async with transaction(app_engine) as session:
        await release_tokens(session, scope=SCOPE, key=KEY, window=WINDOW, tokens=400)

    with pytest.raises(IntegrityError, match="tokens_reserved"):
        async with transaction(app_engine) as session:
            await release_tokens(session, scope=SCOPE, key=KEY, window=WINDOW, tokens=400)

    assert row(counters) == CounterRow(count=1, tokens_reserved=0, tokens_used=0)


async def test_give_back_lowers_the_count_never_below_zero(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    assert await increment(app_engine)

    for _ in range(2):
        async with transaction(app_engine) as session:
            await give_back(session, scope=SCOPE, key=KEY, window=WINDOW)

    assert row(counters) == CounterRow(count=0, tokens_reserved=0, tokens_used=0)


async def test_give_back_without_a_row_does_nothing(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    async with transaction(app_engine) as session:
        await give_back(session, scope=SCOPE, key=KEY, window=WINDOW)

    assert row(counters) is None


async def test_prune_deletes_only_older_windows(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    old = WINDOW - timedelta(days=3)
    assert await increment(app_engine, window=old)
    assert await increment(app_engine, window=old, key="groq:other-model")
    assert await increment(app_engine)

    async with transaction(app_engine) as session:
        deleted = await prune(session, before=WINDOW - timedelta(days=2))

    assert deleted == 2
    assert row(counters, window=old) is None
    assert row(counters) is not None
