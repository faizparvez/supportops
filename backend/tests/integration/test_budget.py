"""Daily model pools: reserve, release, settle and the pre-turn check
(spec 04, AC18, AC19, R26-R28)."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy.ext.asyncio import AsyncEngine

from support.counters import CounterRow, read_counter, reset_rate_counters
from support.llms import (
    RateLimitLikeError,
    ScriptedChatModel,
    ScriptedRunnable,
    llm_call_rows,
    usage,
)
from support.tenants import TwoTenants
from supportops.llm.budget import chain_has_room, release, reserve, settle
from supportops.llm.factory import build_chain, invoke_model, stream_answer
from supportops.llm.pools import Pool
from supportops.llm.tracker import BudgetExhausted, LlmCallTracker, LlmRole, ProviderError

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 22, 15, 30, tzinfo=UTC)
TODAY = datetime(2026, 12, 22, tzinfo=UTC)


def pool(model: str = "model-1", *, tokens: int = 10_000, requests: int = 100) -> Pool:
    return Pool(provider="groq", model=model, daily_token_cap=tokens, daily_request_cap=requests)


def counter(conn: psycopg.Connection, p: Pool) -> CounterRow | None:
    return read_counter(conn, scope="llm_model_day", key=p.key, window=TODAY)


@pytest.fixture
def counters(owner_conn: psycopg.Connection) -> Iterator[psycopg.Connection]:
    reset_rate_counters(owner_conn)
    yield owner_conn
    reset_rate_counters(owner_conn)


async def test_reserve_counts_one_request_and_reserves_tokens(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    p = pool()

    reservation = await reserve(app_engine, p, tokens=300, now=NOW)

    assert reservation is not None
    assert (reservation.pool, reservation.window, reservation.tokens) == (p, TODAY, 300)
    assert counter(counters, p) == CounterRow(count=1, tokens_reserved=300, tokens_used=0)


# AC18 (a pool whose request cap is full is refused even with token room)
async def test_a_full_request_cap_is_refused_even_with_token_room(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    p = pool(requests=2)
    for _ in range(2):
        assert await reserve(app_engine, p, tokens=1, now=NOW) is not None

    assert await reserve(app_engine, p, tokens=1, now=NOW) is None
    assert counter(counters, p) == CounterRow(count=2, tokens_reserved=2, tokens_used=0)


async def test_a_full_token_cap_is_refused(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    p = pool(tokens=1000)
    assert await reserve(app_engine, p, tokens=800, now=NOW) is not None

    assert await reserve(app_engine, p, tokens=201, now=NOW) is None


# AC18 (20 concurrent reservations against room for 10)
async def test_concurrent_reservations_never_overshoot(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    p = pool(tokens=1000)

    results = await asyncio.gather(
        *(reserve(app_engine, p, tokens=100, now=NOW) for _ in range(20))
    )

    assert sum(r is not None for r in results) == 10
    assert counter(counters, p) == CounterRow(count=10, tokens_reserved=1000, tokens_used=0)


async def test_release_returns_tokens_and_keeps_the_request_count(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    p = pool()
    reservation = await reserve(app_engine, p, tokens=300, now=NOW)
    assert reservation is not None

    await release(app_engine, reservation)

    assert counter(counters, p) == CounterRow(count=1, tokens_reserved=0, tokens_used=0)


async def test_settle_replaces_the_reservation_with_used(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    p = pool()
    reservation = await reserve(app_engine, p, tokens=300, now=NOW)
    assert reservation is not None

    await settle(app_engine, reservation, used=120)

    assert counter(counters, p) == CounterRow(count=1, tokens_reserved=0, tokens_used=120)


async def test_chain_has_room_with_no_rows(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    assert await chain_has_room(app_engine, [pool("a"), pool("b")], tokens=100, now=NOW)


async def test_chain_has_room_while_any_pool_has_room(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    full_requests = pool("a", requests=1)
    full_tokens = pool("b", tokens=150)
    open_pool = pool("c", tokens=150)
    assert await reserve(app_engine, full_requests, tokens=1, now=NOW) is not None
    assert await reserve(app_engine, full_tokens, tokens=100, now=NOW) is not None
    assert await reserve(app_engine, open_pool, tokens=10, now=NOW) is not None

    assert await chain_has_room(
        app_engine, [full_requests, full_tokens, open_pool], tokens=100, now=NOW
    )
    assert not await chain_has_room(app_engine, [full_requests, full_tokens], tokens=100, now=NOW)


async def test_chain_has_no_room_when_every_pool_is_full(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    pools = [pool("a", requests=1), pool("b", tokens=100)]
    assert await reserve(app_engine, pools[0], tokens=1, now=NOW) is not None
    reservation = await reserve(app_engine, pools[1], tokens=50, now=NOW)
    assert reservation is not None
    await settle(app_engine, reservation, used=60)

    assert not await chain_has_room(app_engine, pools, tokens=41, now=NOW)
    assert await chain_has_room(app_engine, pools, tokens=40, now=NOW)


async def test_a_new_day_has_room_again(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    p = pool(requests=1)
    assert await reserve(app_engine, p, tokens=1, now=NOW) is not None

    tomorrow = datetime(2026, 12, 23, 0, 0, 1, tzinfo=UTC)
    assert await chain_has_room(app_engine, [p], tokens=1, now=tomorrow)
    assert await reserve(app_engine, p, tokens=1, now=tomorrow) is not None


async def test_a_call_bigger_than_the_cap_never_fits(
    app_engine: AsyncEngine, counters: psycopg.Connection
) -> None:
    p = pool(tokens=100)

    assert not await chain_has_room(app_engine, [p], tokens=101, now=NOW)
    assert await reserve(app_engine, p, tokens=101, now=NOW) is None


# ---------- Through the chain: refusals, usage and cleanup (AC18, AC19) ----------

MESSAGES = [HumanMessage("How long do I have to return an item?")]
ESTIMATE = 500


def chain_pools(**caps: int) -> list[Pool]:
    return [pool(f"chain-{n}", **caps) for n in (1, 2)]


def make_tracker(
    engine: AsyncEngine, world: TwoTenants, pools: list[Pool], role: LlmRole = "answer"
) -> LlmCallTracker:
    return LlmCallTracker(
        engine,
        tenant_id=world.a.id,
        conversation_id=None,
        role=role,
        estimate_tokens=ESTIMATE,
        clock=lambda: NOW,
        chain=pools,
    )


def new_rows(conn: psycopg.Connection, world: TwoTenants) -> list[dict[str, object]]:
    return llm_call_rows(conn, world.a.id, exclude=frozenset({world.a.conversation.llm_call_id}))


# AC18
async def test_all_pools_full_refuses_without_calling_any_model(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    pools = chain_pools(requests=1)
    for p in pools:
        assert await reserve(app_engine, p, tokens=1, now=NOW) is not None
    models = [ScriptedChatModel(), ScriptedChatModel()]
    chain = build_chain(list(zip(pools, models, strict=True)))

    with pytest.raises(BudgetExhausted):
        async for _ in stream_answer(chain, MESSAGES, make_tracker(app_engine, two_tenants, pools)):
            pass

    assert [m.calls for m in models] == [0, 0]
    [row] = new_rows(owner_conn, two_tenants)
    assert (row["status"], row["model"], row["prompt_tokens"], row["completion_tokens"]) == (
        "refused",
        "chain-1",
        0,
        0,
    )


# AC19 (reported usage replaces the estimate)
async def test_reported_usage_replaces_the_estimate(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    pools = chain_pools()
    model = ScriptedChatModel(pieces=["Yes [1]."], usage=usage(100, 20))
    chain = build_chain([(pools[0], model)])

    _ = [
        t
        async for t in stream_answer(chain, MESSAGES, make_tracker(app_engine, two_tenants, pools))
    ]

    assert counter(owner_conn, pools[0]) == CounterRow(count=1, tokens_reserved=0, tokens_used=120)
    [row] = new_rows(owner_conn, two_tenants)
    assert (row["prompt_tokens"], row["completion_tokens"], row["usage_reported"]) == (
        100,
        20,
        True,
    )


# AC19 (no usage reported: the estimate is kept)
async def test_no_reported_usage_keeps_the_estimate(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    pools = chain_pools()
    model = GenericFakeChatModel(messages=iter([AIMessage("Returns are accepted [1].")]))
    chain = build_chain([(pools[0], model)])

    text = "".join(
        [
            t
            async for t in stream_answer(
                chain, MESSAGES, make_tracker(app_engine, two_tenants, pools)
            )
        ]
    )

    assert text == "Returns are accepted [1]."
    assert counter(owner_conn, pools[0]) == CounterRow(
        count=1, tokens_reserved=0, tokens_used=ESTIMATE
    )
    [row] = new_rows(owner_conn, two_tenants)
    assert (row["usage_reported"], row["status"]) == (False, "ok")


# AC19 (a raising call)
async def test_a_raising_call_leaves_tokens_reserved_unchanged(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    pools = chain_pools()
    model = ScriptedChatModel(fail_before=RateLimitLikeError("429"))
    chain = build_chain([(pools[0], model)])

    with pytest.raises(ProviderError):
        async for _ in stream_answer(chain, MESSAGES, make_tracker(app_engine, two_tenants, pools)):
            pass

    assert counter(owner_conn, pools[0]) == CounterRow(count=1, tokens_reserved=0, tokens_used=0)


# AC19 (the consumer closes the stream early)
async def test_a_closed_stream_leaves_tokens_reserved_unchanged(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    pools = chain_pools()
    model = ScriptedChatModel(pieces=["Returns ", "are ", "accepted [1]."])
    chain = build_chain([(pools[0], model)])
    stream = stream_answer(chain, MESSAGES, make_tracker(app_engine, two_tenants, pools))

    assert await anext(stream) == "Returns "
    await stream.aclose()

    assert counter(owner_conn, pools[0]) == CounterRow(count=1, tokens_reserved=0, tokens_used=0)
    [row] = new_rows(owner_conn, two_tenants)
    assert row["status"] == "error"


# AC19 (the task is cancelled mid-stream)
async def test_a_cancelled_call_leaves_tokens_reserved_unchanged(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    pools = chain_pools()
    sent = asyncio.Event()
    model = ScriptedChatModel(pieces=["Returns ", "are "], hang_after=1, sent=sent)
    chain = build_chain([(pools[0], model)])

    async def consume() -> None:
        async for _ in stream_answer(chain, MESSAGES, make_tracker(app_engine, two_tenants, pools)):
            pass

    task = asyncio.create_task(consume())
    await asyncio.wait_for(sent.wait(), timeout=30)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert counter(owner_conn, pools[0]) == CounterRow(count=1, tokens_reserved=0, tokens_used=0)


def build_chain_of(pools: list[Pool], slots: list[ScriptedRunnable]) -> Any:
    """A chain over scripted non-streaming slots, through the real BudgetedModel and fallbacks."""
    return build_chain(list(zip(pools, slots, strict=False)))


# ---------- The non-streaming path: invoke_model (spec 06, R12, R13, AC9) ----------


# R13 (the row carries the call's role, so the cost view can tell classifier from answer)
async def test_invoke_model_writes_one_row_with_the_given_role(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    pools = chain_pools()
    reply = AIMessage("It shipped.", usage_metadata=usage(100, 20))
    chain = build_chain_of(pools, [ScriptedRunnable(reply)])
    tracker = make_tracker(app_engine, two_tenants, pools, role="order_agent")

    result = await invoke_model(chain, MESSAGES, tracker)

    assert result is reply
    assert counter(owner_conn, pools[0]) == CounterRow(count=1, tokens_reserved=0, tokens_used=120)
    [row] = new_rows(owner_conn, two_tenants)
    assert (row["role"], row["status"], row["prompt_tokens"], row["completion_tokens"]) == (
        "order_agent",
        "ok",
        100,
        20,
    )


# AC9 (a raising call)
async def test_a_raising_invoke_releases_its_reservation(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    pools = chain_pools()
    chain = build_chain_of(pools, [ScriptedRunnable(error=RateLimitLikeError("429"))])

    with pytest.raises(ProviderError):
        await invoke_model(chain, MESSAGES, make_tracker(app_engine, two_tenants, pools))

    assert counter(owner_conn, pools[0]) == CounterRow(count=1, tokens_reserved=0, tokens_used=0)
    [row] = new_rows(owner_conn, two_tenants)
    assert row["status"] == "error"


# AC9 (the task is cancelled while the provider call is in flight)
async def test_a_cancelled_invoke_releases_its_reservation(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    pools = chain_pools()
    started = asyncio.Event()
    chain = build_chain_of(pools, [ScriptedRunnable(hang=True, started=started)])
    task = asyncio.create_task(
        invoke_model(chain, MESSAGES, make_tracker(app_engine, two_tenants, pools))
    )
    await asyncio.wait_for(started.wait(), timeout=30)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert counter(owner_conn, pools[0]) == CounterRow(count=1, tokens_reserved=0, tokens_used=0)


# AC18 (nothing is sent when every pool is full)
async def test_invoke_with_every_pool_full_is_budget_exhausted(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    pools = chain_pools(requests=1)
    for p in pools:
        assert await reserve(app_engine, p, tokens=1, now=NOW) is not None
    slots = [ScriptedRunnable(AIMessage("x")), ScriptedRunnable(AIMessage("x"))]

    with pytest.raises(BudgetExhausted):
        await invoke_model(
            build_chain_of(pools, slots), MESSAGES, make_tracker(app_engine, two_tenants, pools)
        )

    assert [slot.calls for slot in slots] == [0, 0]
    [row] = new_rows(owner_conn, two_tenants)
    assert row["status"] == "refused"


# AC9 (a classifier call reserves its own small cap, not the answer's)
async def test_a_classifier_call_reserves_its_prompt_plus_the_classifier_cap(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    from support.settings import make_settings
    from supportops.chat.prompt import estimate_tokens
    from supportops.llm.factory import ROLE_MAX_OUTPUT, estimate_call_tokens

    settings = make_settings()
    prompt = [HumanMessage("x" * 300)]
    expected = estimate_tokens("x" * 300) + ROLE_MAX_OUTPUT["classifier"]

    assert estimate_call_tokens(prompt, "classifier", settings) == expected
    assert expected < estimate_call_tokens(prompt, "answer", settings)

    pools = chain_pools()
    tracker = LlmCallTracker(
        app_engine,
        tenant_id=two_tenants.a.id,
        conversation_id=None,
        role="classifier",
        estimate_tokens=expected,
        clock=lambda: NOW,
        chain=pools,
    )
    reply = {"raw": AIMessage('{"intent": "question"}'), "parsed": object()}
    # No usage reported, so the settled value is the reservation: it shows what was reserved.
    chain = build_chain_of(pools, [ScriptedRunnable(reply)])

    await invoke_model(chain, prompt, tracker)

    assert counter(owner_conn, pools[0]) == CounterRow(
        count=1, tokens_reserved=0, tokens_used=expected
    )
