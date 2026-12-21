"""CSRF on every state-changing route, including ones added later (AC15, R20).

No database needed: the check runs before anything else, so a configured app without a
database gives 403 for a bad token and something other than 403 for a good one.
"""

from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from httpx import AsyncClient

from support.api import api_client, csrf_headers, session_token, use_session
from support.settings import make_settings
from supportops.auth.cookies import CSRF_COOKIE
from supportops.auth.csrf import csrf_token_is_valid, issue_csrf_token
from supportops.main import create_app

SETTINGS = make_settings(app_database_url=None)
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
REJECTED = {"detail": "CSRF check failed"}


def unsafe_routes(app: FastAPI) -> set[tuple[str, str]]:
    """Every (method, path) that changes state. Plain app.routes would miss included routers."""
    found = {
        (method, context.path or "")
        for context in iter_route_contexts(app.routes)
        for method in (context.methods or set()) - SAFE_METHODS
    }
    assert found, "the walk found nothing, so the loops below would pass without testing"
    return found


async def call(
    client: AsyncClient, route: tuple[str, str], headers: dict[str, str] | None = None
) -> tuple[int, object]:
    response = await client.request(*route, headers=headers)
    return response.status_code, response.json() if response.content else None


# AC15
def test_the_walk_finds_the_state_changing_routes() -> None:
    expected = {
        ("POST", path) for path in ("/auth/login", "/auth/logout", "/demo/customer", "/demo/admin")
    }

    assert unsafe_routes(create_app(SETTINGS)) >= expected


# AC15
async def test_every_unsafe_route_rejects_a_missing_or_wrong_token() -> None:
    app = create_app(SETTINGS)
    async with api_client(app) as client:
        use_session(client, session_token(SETTINGS))
        for route in unsafe_routes(app):
            good = await csrf_headers(client)
            assert await call(client, route) == (403, REJECTED), route
            wrong = {"X-CSRF-Token": good["X-CSRF-Token"] + "0"}
            assert await call(client, route, wrong) == (403, REJECTED), route


# AC15 (header and cookie match, but they belong to the session before this one)
async def test_every_unsafe_route_rejects_an_earlier_sessions_token() -> None:
    app = create_app(SETTINGS)
    for route in unsafe_routes(app):
        async with api_client(app) as client:
            use_session(client, session_token(SETTINGS))
            earlier = await csrf_headers(client)
            use_session(client, session_token(SETTINGS))

            assert client.cookies[CSRF_COOKIE] == earlier["X-CSRF-Token"]
            assert await call(client, route, earlier) == (403, REJECTED), route


# AC15
async def test_every_unsafe_route_accepts_the_right_token() -> None:
    app = create_app(SETTINGS)
    for route in unsafe_routes(app):
        async with api_client(app) as client:
            use_session(client, session_token(SETTINGS))
            status, body = await call(client, route, await csrf_headers(client))

            # A role guard may still answer 403 (a customer can't upload, spec 03); what matters
            # is that the CSRF check itself let the request through.
            assert (status, body) != (403, REJECTED), route


# R20 (login itself is protected, with a token issued before there is a session)
async def test_a_visitor_without_a_session_gets_a_working_token() -> None:
    async with api_client(create_app(SETTINGS)) as client:
        headers = await csrf_headers(client)
        response = await client.post("/auth/logout", headers=headers)

    assert response.status_code == 204


# R20 (double submit: another site can make the browser send the cookie, but can't read it)
async def test_a_valid_header_without_its_cookie_is_rejected() -> None:
    async with api_client(create_app(SETTINGS)) as client:
        headers = await csrf_headers(client)
        client.cookies.clear()
        response = await client.post("/auth/logout", headers=headers)

    assert (response.status_code, response.json()) == (403, REJECTED)


# R20 (matching values aren't enough: an attacker who can plant a cookie can't sign it)
async def test_a_planted_unsigned_token_is_rejected() -> None:
    async with api_client(create_app(SETTINGS)) as client:
        client.cookies.set(CSRF_COOKIE, "planted.value", domain="test.local", path="/")
        response = await client.post("/auth/logout", headers={"X-CSRF-Token": "planted.value"})

    assert (response.status_code, response.json()) == (403, REJECTED)


# A non-ASCII header must be a plain 403: hmac.compare_digest raises on non-ASCII text.
async def test_a_non_ascii_token_is_rejected_without_an_error() -> None:
    async with api_client(create_app(SETTINGS)) as client:
        await csrf_headers(client)
        response = await client.post("/auth/logout", headers=[(b"X-CSRF-Token", b"\xe9.\xe9")])

    assert (response.status_code, response.json()) == (403, REJECTED)


def test_tokens_are_random_and_bound() -> None:
    first, second = issue_csrf_token("key", "session-1"), issue_csrf_token("key", "session-1")

    assert first != second
    assert csrf_token_is_valid(first, "key", "session-1")
    assert not csrf_token_is_valid(first, "key", "session-2")
    assert not csrf_token_is_valid(first, "other key", "session-1")
    assert not csrf_token_is_valid("no-dot", "key", "session-1")
