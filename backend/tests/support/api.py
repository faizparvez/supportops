"""Calling the API in tests: an https client, signed-in sessions and CSRF headers."""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4

import psycopg
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from support.tenants import set_tenant
from supportops.auth.cookies import SESSION_COOKIE
from supportops.auth.tokens import create_session_token
from supportops.config import Settings
from supportops.db.models import User
from supportops.graph.runner import open_graph_runner


@asynccontextmanager
async def api_client(
    app: FastAPI, *, client_ip: str = "203.0.113.7", raise_app_exceptions: bool = True
) -> AsyncIterator[AsyncClient]:
    """One browser. https, because outside development the cookies are Secure (R16)."""
    transport = ASGITransport(
        app=app, client=(client_ip, 50000), raise_app_exceptions=raise_app_exceptions
    )
    async with AsyncExitStack() as stack:
        # httpx doesn't run the app's lifespan, which is where production opens the graph
        # runner. An app with fake chat services and no runner of its own gets one here, on this
        # test's loop and closed with the client, so chat tests need no runner plumbing.
        if app.state.chat_services is not None and app.state.graph_runner is None:
            runner = await stack.enter_async_context(open_graph_runner(app.state.settings))
            app.state.graph_runner = runner
        client = await stack.enter_async_context(
            AsyncClient(transport=transport, base_url="https://test")
        )
        yield client


def session_token(
    settings: Settings,
    *,
    role: str = "customer",
    tenant_id: UUID | None = None,
    user_id: UUID | None = None,
) -> str:
    """A valid token without going through a login route. Defaults to a user who doesn't exist."""
    user = User(id=user_id or uuid4(), tenant_id=tenant_id or uuid4(), role=role)
    return create_session_token(user, settings, datetime.now(UTC))[0]


def use_session(client: AsyncClient, token: str) -> None:
    """Replace the browser's session cookie."""
    # "test.local" is how Python's cookie jar stores cookies from https://test; with any other
    # domain the browser would end up holding two session cookies.
    client.cookies.set(SESSION_COOKIE, token, domain="test.local", path="/")


async def csrf_headers(client: AsyncClient) -> dict[str, str]:
    """Fetch a CSRF token for the current session, as the SPA does before each POST."""
    response = await client.get("/auth/csrf")
    assert response.status_code == 200
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def insert_admin(
    conn: psycopg.Connection,
    tenant_id: UUID,
    *,
    email: str = "admin@staff.example",
    can_upload: bool = False,
    password_hash: str | None = None,
) -> UUID:
    """Add an admin as the owner role; the two-tenant fixture only has customers."""
    user_id = uuid4()
    with conn.transaction():
        set_tenant(conn, tenant_id)
        conn.execute(
            "INSERT INTO users (id, tenant_id, email, role, can_upload, password_hash)"
            " VALUES (%s, %s, %s, 'admin', %s, %s)",
            (user_id, tenant_id, email, can_upload, password_hash),
        )
    return user_id
