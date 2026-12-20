"""Cookie attributes in each environment (AC13, R16, R45)."""

from datetime import UTC, datetime
from http.cookies import Morsel, SimpleCookie
from uuid import uuid4

import pytest
from fastapi import Response

from support.settings import make_settings
from supportops.auth.cookies import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    clear_auth_cookies,
    set_csrf_cookie,
    set_session_cookie,
)
from supportops.auth.tokens import create_session_token
from supportops.config import Settings
from supportops.db.models import User

ENVIRONMENTS = [("production", True), ("test", True), ("development", False)]


def cookies_of(response: Response) -> dict[str, Morsel[str]]:
    parsed: dict[str, Morsel[str]] = {}
    for header in response.headers.getlist("set-cookie"):
        parsed.update(SimpleCookie(header))
    return parsed


def signed_in(settings: Settings) -> dict[str, Morsel[str]]:
    response = Response()
    user = User(id=uuid4(), tenant_id=uuid4(), role="customer")
    token, claims = create_session_token(user, settings, datetime.now(UTC))
    set_session_cookie(response, token, claims, settings)
    set_csrf_cookie(response, "csrf-value", settings)
    return cookies_of(response)


# AC13
@pytest.mark.parametrize(("app_env", "secure"), ENVIRONMENTS)
def test_session_cookie_attributes(app_env: str, secure: bool) -> None:
    cookie = signed_in(make_settings(app_env=app_env, session_ttl_hours=3))[SESSION_COOKIE]

    assert cookie["httponly"] is True
    assert cookie["samesite"].lower() == "lax"
    assert cookie["path"] == "/"
    assert cookie["domain"] == ""
    assert bool(cookie["secure"]) is secure
    assert cookie["max-age"] == str(3 * 3600), "the browser drops it when the token expires"


# AC13, R20 (the SPA has to read this one, so it isn't HttpOnly)
@pytest.mark.parametrize(("app_env", "secure"), ENVIRONMENTS)
def test_csrf_cookie_is_readable_by_the_spa(app_env: str, secure: bool) -> None:
    cookie = signed_in(make_settings(app_env=app_env))[CSRF_COOKIE]

    assert cookie.value == "csrf-value"
    assert not cookie["httponly"]
    assert cookie["samesite"].lower() == "lax"
    assert (cookie["path"], cookie["domain"]) == ("/", "")
    assert bool(cookie["secure"]) is secure


# R45 (a browser only deletes a cookie if path and Secure match the one it has)
@pytest.mark.parametrize(("app_env", "secure"), ENVIRONMENTS)
def test_clearing_expires_both_cookies(app_env: str, secure: bool) -> None:
    response = Response()
    clear_auth_cookies(response, make_settings(app_env=app_env))
    cleared = cookies_of(response)

    assert set(cleared) == {SESSION_COOKIE, CSRF_COOKIE}
    for cookie in cleared.values():
        assert cookie.value == ""
        assert cookie["max-age"] == "0"
        assert cookie["path"] == "/"
        assert bool(cookie["secure"]) is secure
