"""The answer chain: per-model pools inside `.with_fallbacks()`, through the real tracker and
budget, with scripted models (spec 04, AC16, R19, R20, R23, R27)."""

from datetime import UTC, datetime

import psycopg
import pytest
from langchain_core.messages import HumanMessage
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from support.counters import read_counter
from support.llms import (
    RateLimitLikeError,
    ScriptedChatModel,
    ScriptedRunnable,
    llm_call_rows,
    structured_result,
)
from support.tenants import TwoTenants
from supportops.llm import budget
from supportops.llm.budget import reserve
from supportops.llm.factory import build_chain, invoke_model, stream_answer
from supportops.llm.pools import Pool
from supportops.llm.tracker import LlmCallTracker, ProviderError

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 22, 15, 30, tzinfo=UTC)
TODAY = datetime(2026, 12, 22, tzinfo=UTC)
ESTIMATE = 500
MESSAGES = [HumanMessage("How long do I have to return an item?")]


def pools() -> list[Pool]:
    groq = [
        Pool(provider="groq", model=f"groq-model-{n}", daily_token_cap=10_000, daily_request_cap=50)
        for n in (1, 2, 3)
    ]
    gemini = Pool(
        provider="google", model="gemini-model", daily_token_cap=10_000, daily_request_cap=50
    )
    return [*groq, gemini]


def models(**per_model: ScriptedChatModel) -> list[ScriptedChatModel]:
    return [
        per_model.get(f"m{n}", ScriptedChatModel(pieces=[f"from model {n} [1]."]))
        for n in (1, 2, 3, 4)
    ]


def tracker(engine: AsyncEngine, world: TwoTenants, chain: list[Pool]) -> LlmCallTracker:
    return LlmCallTracker(
        engine,
        tenant_id=world.a.id,
        conversation_id=None,
        role="answer",
        estimate_tokens=ESTIMATE,
        clock=lambda: NOW,
        chain=chain,
    )


async def fill(engine: AsyncEngine, pool: Pool) -> None:
    """Use the pool's whole token cap, so the next reservation is refused."""
    assert await reserve(engine, pool, tokens=pool.daily_token_cap, now=NOW) is not None


def reserved(conn: psycopg.Connection, pool: Pool) -> int:
    row = read_counter(conn, scope="llm_model_day", key=pool.key, window=TODAY)
    return 0 if row is None else row.tokens_reserved


async def run(
    chain_pools: list[Pool], chain_models: list[ScriptedChatModel], t: LlmCallTracker
) -> str:
    chain = build_chain(list(zip(chain_pools, chain_models, strict=True)))
    return "".join([text async for text in stream_answer(chain, MESSAGES, t)])


def new_rows(conn: psycopg.Connection, world: TwoTenants) -> list[dict[str, object]]:
    return llm_call_rows(conn, world.a.id, exclude=frozenset({world.a.conversation.llm_call_id}))


# AC16 (1)
async def test_a_full_first_pool_skips_its_model_without_calling_it(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    p, m = pools(), models()
    await fill(app_engine, p[0])

    text = await run(p, m, tracker(app_engine, two_tenants, p))

    assert text == "from model 2 [1]."
    assert [model.calls for model in m] == [0, 1, 0, 0]
    [row] = new_rows(owner_conn, two_tenants)
    assert (row["model"], row["fallback_used"], row["status"]) == ("groq-model-2", True, "ok")


# AC16 (2)
async def test_a_provider_error_before_the_first_chunk_falls_through_and_releases(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    p = pools()
    m = models(m2=ScriptedChatModel(fail_before=RateLimitLikeError("429 from model 2")))
    await fill(app_engine, p[0])
    before = reserved(owner_conn, p[1])

    text = await run(p, m, tracker(app_engine, two_tenants, p))

    assert text == "from model 3 [1]."
    assert [model.calls for model in m] == [0, 1, 1, 0]
    assert reserved(owner_conn, p[1]) == before
    [row] = new_rows(owner_conn, two_tenants)
    assert (row["provider"], row["model"], row["fallback_used"], row["status"]) == (
        "groq",
        "groq-model-3",
        True,
        "ok",
    )


# AC16 (3)
async def test_full_groq_pools_fall_through_to_gemini(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    p, m = pools(), models()
    for pool in p[:3]:
        await fill(app_engine, pool)

    text = await run(p, m, tracker(app_engine, two_tenants, p))

    assert text == "from model 4 [1]."
    assert [model.calls for model in m] == [0, 0, 0, 1]
    [row] = new_rows(owner_conn, two_tenants)
    assert (row["provider"], row["model"], row["fallback_used"]) == ("google", "gemini-model", True)


async def test_the_first_model_answering_is_not_a_fallback(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    p, m = pools(), models()

    assert await run(p, m, tracker(app_engine, two_tenants, p)) == "from model 1 [1]."

    [row] = new_rows(owner_conn, two_tenants)
    assert (row["model"], row["fallback_used"], row["status"]) == ("groq-model-1", False, "ok")
    assert row["latency_ms"] is not None


# AC16 (failure after the first chunk: no fallback)
async def test_a_failure_after_two_chunks_is_a_provider_error_with_no_fallback(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    p = pools()
    m = models(m1=ScriptedChatModel(pieces=["Returns ", "are ", "accepted"], fail_after=2))
    chain = build_chain(list(zip(p, m, strict=True)))
    received: list[str] = []

    with pytest.raises(ProviderError):
        async for text in stream_answer(chain, MESSAGES, tracker(app_engine, two_tenants, p)):
            received.append(text)

    assert received == ["Returns ", "are "]
    assert [model.calls for model in m] == [1, 0, 0, 0]
    assert reserved(owner_conn, p[0]) == 0
    [row] = new_rows(owner_conn, two_tenants)
    assert (row["model"], row["status"]) == ("groq-model-1", "error")


async def test_every_model_failing_is_a_provider_error(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    p = pools()
    m = [ScriptedChatModel(fail_before=RateLimitLikeError(f"429 from {n}")) for n in range(4)]

    with pytest.raises(ProviderError):
        await run(p, m, tracker(app_engine, two_tenants, p))

    assert [model.calls for model in m] == [1, 1, 1, 1]
    assert [reserved(owner_conn, pool) for pool in p] == [0, 0, 0, 0]
    [row] = new_rows(owner_conn, two_tenants)
    assert row["status"] == "error"


async def test_a_database_error_while_reserving_is_a_provider_error_not_a_full_budget(
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing was sent, but no pool was full either: "the AI budget is used up" would be a
    lie (seen 2026-12-23 when Neon's hostname briefly didn't resolve)."""

    async def unreachable(*args: object, **kwargs: object) -> None:
        raise OperationalError("SELECT", {}, Exception("failed to resolve host"))

    monkeypatch.setattr(budget, "reserve", unreachable)
    p, m = pools(), models()

    with pytest.raises(ProviderError):
        await run(p, m, tracker(app_engine, two_tenants, p))

    assert [model.calls for model in m] == [0, 0, 0, 0]
    [row] = new_rows(owner_conn, two_tenants)
    assert row["status"] == "error"


# ---------- E4: a truncated or unparsed structured result falls through (spec 06, R12, AC9) ----


class Verdict:
    """Stands in for a parsed classifier schema."""


def structured_chain(
    p: list[Pool], results: list[dict[str, object]]
) -> tuple[object, list[ScriptedRunnable]]:
    slots = [ScriptedRunnable(result) for result in results]
    return build_chain(list(zip(p, slots, strict=False))), slots


async def assert_second_slot_answered(
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    world: TwoTenants,
    p: list[Pool],
    results: list[dict[str, object]],
) -> None:
    chain, slots = structured_chain(p, results)
    answer = results[1]

    result = await invoke_model(chain, MESSAGES, tracker(app_engine, world, p))  # type: ignore[arg-type]

    assert result is answer
    assert [slot.calls for slot in slots] == [1, 1]
    # Both slots spent real tokens, so both are settled; nothing is left reserved.
    first = read_counter(owner_conn, scope="llm_model_day", key=p[0].key, window=TODAY)
    second = read_counter(owner_conn, scope="llm_model_day", key=p[1].key, window=TODAY)
    assert first is not None and second is not None
    assert (first.tokens_reserved, first.tokens_used) == (0, 130)
    assert (second.tokens_reserved, second.tokens_used) == (0, 120)
    [row] = new_rows(owner_conn, world)
    assert (row["model"], row["fallback_used"], row["status"]) == ("groq-model-2", True, "ok")


# E4: the JSON was cut off by the output cap
async def test_a_truncated_structured_result_falls_through_to_the_next_model(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    results = [
        structured_result(None, finish_reason="length", tokens=(100, 30)),
        structured_result(Verdict()),
    ]
    await assert_second_slot_answered(app_engine, owner_conn, two_tenants, pools(), results)


# E4: the provider answered but the schema did not parse
async def test_an_unparsed_structured_result_falls_through_to_the_next_model(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    broken = structured_result(None, tokens=(100, 30))
    broken["parsing_error"] = ValueError("not valid JSON")
    await assert_second_slot_answered(
        app_engine, owner_conn, two_tenants, pools(), [broken, structured_result(Verdict())]
    )


# E4: an exhausted chain is an ordinary provider error (the "unavailable" path)
async def test_every_slot_truncated_is_a_provider_error(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    p = pools()
    results = [structured_result(None, finish_reason="length") for _ in p]
    chain, slots = structured_chain(p, results)

    with pytest.raises(ProviderError):
        await invoke_model(chain, MESSAGES, tracker(app_engine, two_tenants, p))  # type: ignore[arg-type]

    assert [slot.calls for slot in slots] == [1, 1, 1, 1]
    assert [reserved(owner_conn, pool) for pool in p] == [0, 0, 0, 0]
    [row] = new_rows(owner_conn, two_tenants)
    assert row["status"] == "error"
