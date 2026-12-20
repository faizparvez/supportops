"""The two auth cookies, and the only place that sets their attributes (R16, ADR-0024)."""

from typing import Literal, TypedDict

from fastapi import Response

from supportops.auth.tokens import SessionClaims
from supportops.config import Settings

SESSION_COOKIE = "session"
CSRF_COOKIE = "csrf_token"


class _Attributes(TypedDict):
    path: str
    secure: bool
    samesite: Literal["lax"]


def _attributes(settings: Settings) -> _Attributes:
    # No Domain: the cookie then goes only to this exact host, not to its subdomains.
    # Not Secure in development, which runs on http://localhost.
    return {"path": "/", "secure": settings.app_env != "development", "samesite": "lax"}


def set_session_cookie(
    response: Response, token: str, claims: SessionClaims, settings: Settings
) -> None:
    """Send the session token. HttpOnly, so a script injected into the page can't read it."""
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=claims.exp - claims.iat,
        httponly=True,
        **_attributes(settings),
    )


def set_csrf_cookie(response: Response, token: str, settings: Settings) -> None:
    """Send the CSRF token. Readable by the SPA, which copies it into X-CSRF-Token (R20)."""
    response.set_cookie(CSRF_COOKIE, token, httponly=False, **_attributes(settings))


def clear_auth_cookies(response: Response, settings: Settings) -> None:
    """Sign the browser out (R45). The attributes must match, or the browser keeps the cookies."""
    response.delete_cookie(SESSION_COOKIE, httponly=True, **_attributes(settings))
    response.delete_cookie(CSRF_COOKIE, **_attributes(settings))
