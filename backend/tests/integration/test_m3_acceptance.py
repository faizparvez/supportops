"""Acceptance tests for spec 04 (M3) over HTTP, written from the spec as a contract. They fill the
gaps the build-time tests leave: the order of the route's refusals (R39), the 409 for a
conversation that isn't active, errors after streaming starts, what the counters store (R24) and
the finer points of the login limit (R43). Fake models only: no provider is ever called (R54).

AC30 (R6, R39): test_an_unknown_conversation_gets_the_same_404_as_someone_elses
R39 (409):      test_a_conversation_that_is_not_active_is_409_and_writes_nothing
R39 (order):    test_refusals_follow_the_spec_order_and_never_count_against_the_ip_limit,
                test_the_ip_limit_is_checked_before_the_budget,
                test_the_budget_is_checked_before_the_provider_key,
                test_message_length_bounds_are_inclusive
R37:            test_a_turn_sets_the_conversations_updated_at
AC31 (R20, R23, R27, R37, R41):
                test_a_failure_after_the_first_token_ends_with_one_fixed_error,
                test_every_model_failing_before_a_token_ends_with_one_provider_error
AC36 (R44):     test_suggestions_are_the_first_three_starters_even_after_one_was_asked
R24:            test_rate_counter_keys_never_hold_a_raw_ip_or_email
AC35 (R43):     test_a_blocked_ip_is_refused_before_the_tenant_is_looked_up,
                test_the_account_limit_ignores_the_case_of_the_email,
                test_a_success_between_failures_keeps_only_failures_counted
"""

import json
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from langchain_core.language_models import BaseChatModel
from pydantic import SecretStr

from support.api import api_client, csrf_headers, insert_admin, session_token, use_session
from support.chat import (
    NOW,
    TENANT_SETTINGS,
    TODAY,
    add_chat_chunks,
    chat_pool,
    chat_services,
    chat_settings,
    messages_of,
)
from support.counters import read_counter
from support.llms import RateLimitLikeError, ScriptedChatModel, llm_call_rows
from support.sse import names, parse_sse
from support.tenants import SeededUser, TwoTenants, set_tenant
from supportops.api import auth as auth_api
from supportops.auth import passwords
from supportops.config import Settings
from supportops.llm.pools import Pool

pytestmark = pytest.mark.integration

QUESTION = "How long do I have to return an item?"
ANSWER = "Returns are accepted within 30 days [1]."
NOT_FOUND = {"detail": "Not found"}
REFUSED = {"awaiting_approval": "awaiting_approval", "closed": "conversation_closed"}
TOO_MANY_MESSAGES = {"detail": "Too many messages"}
BUDGET = {"detail": "budget_exhausted"}
TOO_MANY_SIGN_INS = {"detail": "Too many sign-in attempts"}
# The fixed text of an `error` event with code provider_error (spec R41: never exception text).
PROVIDER_ERROR = {
    "code": "provider_error",
    "message": "The assistant is unavailable right now. Please try again.",
}
ADMIN_EMAIL = "uploads@staff.example"
PASSWORD = "a-long-test-password-123"  # noqa: S105
DEFAULT_IP = "203.0.113.7"


# ---------------------------------------------------------------------------- setup helpers


@pytest.fixture
def world(owner_conn: psycopg.Connection, two_tenants: TwoTenants) -> TwoTenants:
    """Both tenants with indexed chunks; tenant A has starter questions and a support contact."""
    add_chat_chunks(owner_conn, two_tenants)
    with owner_conn.transaction():
        set_tenant(owner_conn, two_tenants.a.id)
        owner_conn.execute(
            "UPDATE tenants SET settings = settings || %s::jsonb WHERE id = %s",
            (json.dumps(TENANT_SETTINGS), two_tenants.a.id),
        )
    return two_tenants


def settings_for(app_database_url: SecretStr, **overrides: Any) -> Settings:
    """Chat settings with the per-IP limits out of the way unless a test sets them."""
    values: dict[str, Any] = {
        "app_database_url": app_database_url,
        "chat_messages_per_ip_per_hour": 1000,
        "chat_messages_per_ip_per_day": 1000,
    }
    values.update(overrides)
    return chat_settings(**values)


@asynccontextmanager
async def chat_app(
    settings: Settings, models: Sequence[BaseChatModel], *, pools: Sequence[Pool] | None = None
) -> AsyncIterator[FastAPI]:
    """The real app over fake models, with the clock frozen at NOW."""
    from supportops.main import create_app

    services = chat_services(settings, models, pools=pools)
    app = create_app(settings, chat_services=services, clock=lambda: NOW)
    try:
        yield app
    finally:
        await app.state.database.engine.dispose()


@asynccontextmanager
async def as_customer(
    app: FastAPI, settings: Settings, tenant_id: UUID, user: SeededUser, *, ip: str = DEFAULT_IP
) -> AsyncIterator[AsyncClient]:
    async with api_client(app, client_ip=ip) as client:
        use_session(client, session_token(settings, tenant_id=tenant_id, user_id=user.id))
        yield client


async def start(client: AsyncClient) -> UUID:
    response = await client.post("/conversations", headers=await csrf_headers(client))
    assert response.status_code == 201, response.text
    return UUID(response.json()["id"])


async def send(
    client: AsyncClient, conversation_id: UUID | str, content: str = QUESTION
) -> Response:
    return await client.post(
        f"/chat/{conversation_id}/messages",
        headers=await csrf_headers(client),
        json={"content": content},
    )


def chat_ip_rows(conn: psycopg.Connection) -> int:
    """How many per-IP chat counters exist (rate_counters has no RLS; the fixture empties it)."""
    row = conn.execute(
        "SELECT count(*) FROM rate_counters WHERE scope IN ('chat_ip_hour', 'chat_ip_day')"
    ).fetchone()
    assert row is not None
    return int(row[0])


def set_status(
    conn: psycopg.Connection, tenant_id: UUID, conversation_id: UUID, status: str
) -> None:
    with conn.transaction():
        set_tenant(conn, tenant_id)
        conn.execute(
            "UPDATE conversations SET status = %s WHERE tenant_id = %s AND id = %s",
            (status, tenant_id, conversation_id),
        )


def fill_pools(conn: psycopg.Connection, pools: Sequence[Pool]) -> None:
    """Use up every pool's requests for today, as the owner."""
    for pool in pools:
        conn.execute(
            "INSERT INTO rate_counters (scope, key, window_start, count)"
            " VALUES ('llm_model_day', %s, %s, %s)"
            " ON CONFLICT (scope, key, window_start) DO UPDATE SET count = EXCLUDED.count",
            (pool.key, TODAY, pool.daily_request_cap),
        )


# ------------------------------------------------------------- refusals before the stream (R39)


# AC30 (R6: "doesn't exist" and "not yours" get the same answer, and nothing is written)
async def test_an_unknown_conversation_gets_the_same_404_as_someone_elses(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    settings = settings_for(app_database_url)
    model = ScriptedChatModel()
    async with (
        chat_app(settings, [model]) as app,
        as_customer(app, settings, world.a.id, world.a2) as client,
    ):
        missing = await send(client, uuid4())
        not_yours = await send(client, world.a.conversation.id)  # A1's

    assert (missing.status_code, missing.json()) == (404, NOT_FOUND)
    assert (not_yours.status_code, not_yours.json()) == (404, NOT_FOUND)
    assert model.calls == 0
    assert chat_ip_rows(owner_conn) == 0, "a 404 writes nothing, not even a counter"


# R39, spec 06 R10 (`awaiting_approval` and `closed` refuse; `escalated` keeps chatting)
@pytest.mark.parametrize("status", ["awaiting_approval", "closed"])
async def test_a_conversation_that_is_not_active_is_409_and_writes_nothing(
    status: str, app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    settings = settings_for(app_database_url)
    model = ScriptedChatModel()
    a, conversation = world.a, world.a.conversation.id
    set_status(owner_conn, a.id, conversation, status)
    before = messages_of(owner_conn, a.id, conversation)
    async with (
        chat_app(settings, [model]) as app,
        as_customer(app, settings, a.id, world.a1) as client,
    ):
        response = await send(client, conversation)

    assert (response.status_code, response.json()) == (409, {"detail": REFUSED[status]})
    assert messages_of(owner_conn, a.id, conversation) == before
    assert model.calls == 0
    assert chat_ip_rows(owner_conn) == 0


# R39 (auth, then body, then ownership, then status; none of them counts a chat message)
@pytest.mark.parametrize(
    ("case", "expected"),
    [
        pytest.param("no-session-and-too-long", 401, id="auth-before-body"),
        pytest.param("too-long-to-someone-elses", 422, id="body-before-ownership"),
        pytest.param("someone-elses-closed", 404, id="ownership-before-status"),
    ],
)
async def test_refusals_follow_the_spec_order_and_never_count_against_the_ip_limit(
    case: str,
    expected: int,
    app_database_url: SecretStr,
    owner_conn: psycopg.Connection,
    world: TwoTenants,
) -> None:
    settings = settings_for(app_database_url, chat_max_message_chars=1000)
    model = ScriptedChatModel()
    a, conversation = world.a, world.a.conversation.id  # owned by A1
    if case == "someone-elses-closed":
        set_status(owner_conn, a.id, conversation, "closed")
    content = QUESTION if case == "someone-elses-closed" else "x" * 1001
    before = messages_of(owner_conn, a.id, conversation)
    async with chat_app(settings, [model]) as app, api_client(app) as client:
        if case != "no-session-and-too-long":
            use_session(client, session_token(settings, tenant_id=a.id, user_id=world.a2.id))
        response = await send(client, conversation, content)

    assert response.status_code == expected, response.text
    assert messages_of(owner_conn, a.id, conversation) == before
    assert model.calls == 0
    assert chat_ip_rows(owner_conn) == 0


# R39 (the per-IP limit comes before the budget check)
async def test_the_ip_limit_is_checked_before_the_budget(
    app_database_url: SecretStr, world: TwoTenants
) -> None:
    settings = settings_for(app_database_url, chat_messages_per_ip_per_hour=1)
    model = ScriptedChatModel(pieces=[ANSWER])
    pools = [chat_pool(1, requests=1)]  # the first turn uses the pool's only request
    async with (
        chat_app(settings, [model], pools=pools) as app,
        as_customer(app, settings, world.a.id, world.a1) as client,
    ):
        conversation = await start(client)
        first = await send(client, conversation)
        second = await send(client, conversation)

    assert first.status_code == 200
    assert names(parse_sse(first.text))[-1] == "done"
    # Both the IP limit and the pool are full now: the IP limit must be the one that answers.
    assert (second.status_code, second.json()) == (429, TOO_MANY_MESSAGES)
    assert "retry-after" in second.headers
    assert model.calls == 1


# R39 (the budget check comes before the provider-key check)
async def test_the_budget_is_checked_before_the_provider_key(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    settings = settings_for(app_database_url, groq_api_key=None)
    pools = [chat_pool(1, requests=1)]
    fill_pools(owner_conn, pools)
    model = ScriptedChatModel()
    async with (
        chat_app(settings, [model], pools=pools) as app,
        as_customer(app, settings, world.a.id, world.a1) as client,
    ):
        response = await send(client, world.a.conversation.id)

    assert (response.status_code, response.json()) == (429, BUDGET)
    assert "retry-after" in response.headers
    assert model.calls == 0


# R39 (1 to CHAT_MAX_MESSAGE_CHARS characters, both ends included)
@pytest.mark.parametrize(
    ("length", "expected"),
    [
        pytest.param(1, 200, id="one-char"),
        pytest.param(200, 200, id="exactly-the-maximum"),
        pytest.param(201, 422, id="one-over"),
    ],
)
async def test_message_length_bounds_are_inclusive(
    length: int,
    expected: int,
    app_database_url: SecretStr,
    owner_conn: psycopg.Connection,
    world: TwoTenants,
) -> None:
    settings = settings_for(app_database_url, chat_max_message_chars=200)
    a, conversation = world.a, world.a.conversation.id
    before = len(messages_of(owner_conn, a.id, conversation))
    async with (
        chat_app(settings, [ScriptedChatModel(pieces=[ANSWER])]) as app,
        as_customer(app, settings, a.id, world.a1) as client,
    ):
        response = await send(client, conversation, "x" * length)

    assert response.status_code == expected, response.text
    after = len(messages_of(owner_conn, a.id, conversation))
    if expected == 200:
        assert names(parse_sse(response.text))[-1] == "done"
        assert after == before + 2, "the user message and the assistant message"
    else:
        assert after == before


# ------------------------------------------------------------------------ a turn's side effects


# R37 (the conversation's updated_at is set by a turn)
async def test_a_turn_sets_the_conversations_updated_at(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    a, conversation = world.a, world.a.conversation.id
    long_ago = datetime(2000, 1, 1, tzinfo=UTC)
    with owner_conn.transaction():
        set_tenant(owner_conn, a.id)
        owner_conn.execute(
            "UPDATE conversations SET updated_at = %s WHERE tenant_id = %s AND id = %s",
            (long_ago, a.id, conversation),
        )
    settings = settings_for(app_database_url)
    async with (
        chat_app(settings, [ScriptedChatModel(pieces=[ANSWER])]) as app,
        as_customer(app, settings, a.id, world.a1) as client,
    ):
        response = await send(client, conversation)

    assert response.status_code == 200
    with owner_conn.transaction():
        set_tenant(owner_conn, a.id)
        row = owner_conn.execute(
            "SELECT updated_at FROM conversations WHERE tenant_id = %s AND id = %s",
            (a.id, conversation),
        ).fetchone()
    assert row is not None
    assert row[0] > long_ago


# AC31 (R20, R37, R41: an error after the first chunk ends the stream with one fixed `error`,
# no `done`, no later model, and no assistant message; R23: the call still gets its row)
async def test_a_failure_after_the_first_token_ends_with_one_fixed_error(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    settings = settings_for(app_database_url)
    failing = ScriptedChatModel(
        pieces=["Returns are ", "accepted ", "within 30 days [1]."], fail_after=2
    )
    later = ScriptedChatModel(pieces=[ANSWER])
    async with (
        chat_app(settings, [failing, later]) as app,
        as_customer(app, settings, world.a.id, world.a1) as client,
    ):
        conversation = await start(client)
        response = await send(client, conversation)

    assert response.status_code == 200
    events = parse_sse(response.text)
    assert names(events) == ["intent", "token", "token", "error"]
    assert events[-1][1] == PROVIDER_ERROR
    assert "scripted failure" not in response.text, "exception text must never reach the client"
    assert later.calls == 0
    saved = messages_of(owner_conn, world.a.id, conversation)
    assert [(m["role"], m["content"]) for m in saved] == [("user", QUESTION)]
    rows = [
        r
        for r in llm_call_rows(owner_conn, world.a.id)
        if r["conversation_id"] == conversation and r["role"] == "answer"  # not the classifier's
    ]
    assert [r["status"] for r in rows] == ["error"]


# AC31 (R20, R27, R41: every model failing before its first chunk is one provider_error, and every
# reservation is released)
async def test_every_model_failing_before_a_token_ends_with_one_provider_error(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    settings = settings_for(app_database_url)
    models = [
        ScriptedChatModel(fail_before=RateLimitLikeError("provider-secret-one")),
        ScriptedChatModel(fail_before=RateLimitLikeError("provider-secret-two")),
    ]
    async with (
        chat_app(settings, models) as app,
        as_customer(app, settings, world.a.id, world.a1) as client,
    ):
        conversation = await start(client)
        response = await send(client, conversation)

    assert response.status_code == 200
    assert [e for e in parse_sse(response.text) if e[0] != "intent"] == [("error", PROVIDER_ERROR)]
    assert "provider-secret" not in response.text
    assert [model.calls for model in models] == [1, 1]
    saved = messages_of(owner_conn, world.a.id, conversation)
    assert [m["role"] for m in saved] == ["user"]
    for n in (1, 2):
        row = read_counter(owner_conn, scope="llm_model_day", key=chat_pool(n).key, window=TODAY)
        assert row is not None and row.tokens_reserved == 0, f"pool {n} kept its reservation"


# AC36 (R44: the first 3 starter questions in stored order, with no de-duplication)
async def test_suggestions_are_the_first_three_starters_even_after_one_was_asked(
    app_database_url: SecretStr, world: TwoTenants
) -> None:
    settings = settings_for(app_database_url)
    starters = TENANT_SETTINGS["starter_questions"]
    assert len(starters) > 3, "the setup needs more than 3 starters to show the cut"
    async with (
        chat_app(settings, [ScriptedChatModel(pieces=[ANSWER])]) as app,
        as_customer(app, settings, world.a.id, world.a1) as client,
    ):
        conversation = await start(client)
        response = await send(client, conversation, starters[0])

    events = parse_sse(response.text)
    suggestions = [data for name, data in events if name == "suggestions"]
    assert suggestions == [{"items": starters[:3], "human_offer": None}]


# ------------------------------------------------------------------------- counters (R24)


# R24 (keys hold only hash output or a pool name: never a raw IP, email or tenant slug)
async def test_rate_counter_keys_never_hold_a_raw_ip_or_email(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    ip, email = "198.51.100.23", "Key.Probe@Staff.example"
    settings = settings_for(app_database_url)
    async with chat_app(settings, [ScriptedChatModel(pieces=[ANSWER])]) as app:
        async with api_client(app, client_ip=ip) as anonymous:
            for _ in range(2):
                failed = await anonymous.post(
                    "/auth/login",
                    json={"tenant": world.a.slug, "email": email, "password": "wrong-password"},
                    headers=await csrf_headers(anonymous),
                )
                assert failed.status_code == 401
        async with as_customer(app, settings, world.a.id, world.a1, ip=ip) as client:
            assert (await send(client, world.a.conversation.id)).status_code == 200

    rows = owner_conn.execute("SELECT scope, key FROM rate_counters").fetchall()
    assert {"login_ip", "login_account", "chat_ip_hour", "chat_ip_day"} <= {s for s, _ in rows}
    for scope, key in rows:
        for raw in (ip, email.lower(), "staff.example", world.a.slug):
            assert raw not in key.lower(), f"{scope} key holds {raw!r}"


# ---------------------------------------------------------------------- login limit (R43)


@pytest.fixture
async def login_app(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> AsyncIterator[FastAPI]:
    """Tenant A's admin with a known password, and an app whose clock is frozen, so every
    attempt lands in the same 15-minute window."""
    hashed = await passwords.hash_password(PASSWORD)
    insert_admin(owner_conn, two_tenants.a.id, email=ADMIN_EMAIL, password_hash=hashed)
    settings = settings_for(app_database_url)
    async with chat_app(settings, [ScriptedChatModel()]) as app:
        yield app


@pytest.fixture
def verified(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Counts calls to verify_password from the login route: each one is an Argon2 run."""
    calls: list[int] = []
    real = auth_api.verify_password

    async def spy(password: str, password_hash: str | None) -> bool:
        calls.append(1)
        return await real(password, password_hash)

    monkeypatch.setattr(auth_api, "verify_password", spy)
    return calls


async def log_in(
    app: FastAPI,
    *,
    ip: str,
    tenant: str = "tenant-a",
    email: str = ADMIN_EMAIL,
    password: str = "wrong-password",  # noqa: S107
) -> Response:
    """One sign-in attempt from a fresh browser at `ip`."""
    async with api_client(app, client_ip=ip) as client:
        return await client.post(
            "/auth/login",
            json={"tenant": tenant, "email": email, "password": password},
            headers=await csrf_headers(client),
        )


def assert_limited(response: Response) -> None:
    assert (response.status_code, response.json()) == (429, TOO_MANY_SIGN_INS)
    assert int(response.headers["retry-after"]) > 0


# AC35 (R43: the limit runs before any tenant lookup, so even an unknown tenant is refused
# without Argon2 once the IP is blocked)
async def test_a_blocked_ip_is_refused_before_the_tenant_is_looked_up(
    login_app: FastAPI, verified: list[int]
) -> None:
    ip = "198.51.100.40"
    failures = [(await log_in(login_app, ip=ip)).status_code for _ in range(10)]
    before = len(verified)

    blocked = await log_in(login_app, ip=ip, tenant="no-such-tenant")

    assert failures == [401] * 10
    assert_limited(blocked)
    assert len(verified) == before


# AC35 (R43: the account key uses the lowercased email, so changing its case doesn't reset it)
async def test_the_account_limit_ignores_the_case_of_the_email(
    login_app: FastAPI, verified: list[int]
) -> None:
    spellings = [ADMIN_EMAIL.upper(), ADMIN_EMAIL.title(), "Uploads@STAFF.example", ADMIN_EMAIL]
    failures = []
    for n in range(20):
        email = spellings[n % len(spellings)]
        response = await log_in(login_app, ip=f"198.51.100.{n + 1}", email=email)
        failures.append(response.status_code)
    before = len(verified)

    locked = await log_in(login_app, ip="198.51.100.200", email=ADMIN_EMAIL)
    verified_for_locked = len(verified) - before
    other_account = await log_in(login_app, ip="198.51.100.201", email="someone@staff.example")

    assert failures == [401] * 20
    assert_limited(locked)
    assert verified_for_locked == 0, "a locked account costs no Argon2"
    assert other_account.status_code == 401, "only the attacked account is locked"


# AC35 (R43: a success gives its count back, so only failures stay counted)
async def test_a_success_between_failures_keeps_only_failures_counted(login_app: FastAPI) -> None:
    ip = "198.51.100.60"
    failures = [(await log_in(login_app, ip=ip)).status_code for _ in range(9)]
    success = await log_in(login_app, ip=ip, password=PASSWORD)
    tenth_failure = await log_in(login_app, ip=ip)
    eleventh_failure = await log_in(login_app, ip=ip)

    assert failures == [401] * 9
    assert success.status_code == 200
    assert tenth_failure.status_code == 401, "the success must not have used up a count"
    assert_limited(eleventh_failure)
