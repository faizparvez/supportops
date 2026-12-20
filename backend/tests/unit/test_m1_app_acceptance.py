"""Acceptance tests for spec 02 (M1) that need no database: app-wide rules and CI wiring.

AC15: test_a_new_state_changing_route_is_protected_by_default
AC27 (R36): test_vite_proxies_every_api_route, test_spa_pages_never_collide_with_api_routes
AC31: test_ci_checks_the_leak_count_after_the_tests
AC35 (R29): test_signed_in_routes_are_unavailable_without_a_database
"""

import re
from pathlib import Path

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.routing import iter_route_contexts

from support.api import api_client, csrf_headers, session_token, use_session
from support.settings import make_settings
from supportops.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[3]
SETTINGS = make_settings(app_database_url=None, spike_enabled=False)
# FastAPI's own documentation pages; the SPA doesn't use them.
FRAMEWORK_PATHS = {"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}


def api_paths(app: FastAPI) -> set[str]:
    """Every path the API serves, including those of nested routers."""
    paths = {context.path or "" for context in iter_route_contexts(app.routes)} - FRAMEWORK_PATHS
    assert {"/health", "/orders", "/auth/me", "/demo/customer"} <= paths, "the walk missed routes"
    return paths


# AC15 (R20 names four methods, but M1 only has POST routes, so the route walk covers just one)
@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
async def test_a_new_state_changing_route_is_protected_by_default(method: str) -> None:
    handled: list[str] = []
    router = APIRouter()

    @router.api_route("/test/change", methods=[method])
    def change() -> str:
        handled.append(method)
        return "changed"

    app = create_app(SETTINGS)
    app.include_router(router)
    async with api_client(app) as client:
        use_session(client, session_token(SETTINGS))
        headers = await csrf_headers(client)
        refused = await client.request(method, "/test/change")
        assert refused.status_code == 403
        assert handled == [], "refused before the route ran"

        accepted = await client.request(method, "/test/change", headers=headers)

    assert accepted.status_code == 200
    assert handled == [method]


# AC35 (R29: every route that needs the database, not only the login ones)
@pytest.mark.parametrize("path", ["/auth/me", "/orders"])
async def test_signed_in_routes_are_unavailable_without_a_database(path: str) -> None:
    settings = make_settings(app_env="production", database_url=None, app_database_url=None)
    async with api_client(create_app(settings)) as client:
        use_session(client, session_token(settings))
        response = await client.get(path)

    assert (response.status_code, response.json()) == (503, {"detail": "Service unavailable"})


def proxied_prefixes() -> set[str]:
    config = (REPO_ROOT / "frontend" / "vite.config.ts").read_text(encoding="utf-8")
    block = re.search(r"proxy:\s*\{([^}]*)\}", config)
    assert block, "vite.config.ts has no proxy"
    return set(re.findall(r"['\"](/[\w-]+)['\"]\s*:", block.group(1)))


# AC27 (an API path missing here would reach Vite, which answers with the SPA's HTML)
def test_vite_proxies_every_api_route() -> None:
    prefixes = proxied_prefixes()

    assert prefixes >= {"/auth", "/demo", "/orders", "/health"}
    missed = {
        path for path in api_paths(create_app(SETTINGS)) if not path.startswith(tuple(prefixes))
    }
    assert missed == set()


# AC27 (Vite matches by prefix, so a page under a proxied prefix would open the API instead)
def test_spa_pages_never_collide_with_api_routes() -> None:
    source = (REPO_ROOT / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    pages = set(re.findall(r"path=\"(/[^\"]*)\"", source))

    assert pages >= {"/app/login", "/app/orders", "/app/admin"}
    assert not [page for page in pages if page.startswith(tuple(proxied_prefixes()))]
    assert not pages & api_paths(create_app(SETTINGS))


# AC31 (the counter is worthless if CI doesn't run the check, or lets it fail)
def test_ci_checks_the_leak_count_after_the_tests() -> None:
    workflow = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    backend = workflow[workflow.index("\n  backend:") : workflow.index("\n  frontend:")]

    assert re.search(r"^\s+LEAK_REPORT: \S+", backend, re.MULTILINE), "pytest writes no report"
    assert backend.index("-m pytest") < backend.index("scripts/check_leaks.py")
    assert "continue-on-error" not in backend
