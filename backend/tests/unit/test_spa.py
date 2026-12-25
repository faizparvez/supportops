"""The built SPA served under /app by the API (spec 05: R4-R8, AC4-AC8).

The SPA must never mask the API (R5): that rule is security-relevant, because a catch-all
that answered API paths with HTML would hide errors and could shadow a real route.
"""

import logging
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from support.settings import make_settings
from supportops.api import health
from supportops.api.spa import spa_is_built
from supportops.main import create_app

INDEX_HTML = '<!doctype html><html><head><script src="/app/assets/app-abc123.js"></script></head><body><div id="root"></div></body></html>'  # noqa: E501
ASSET_JS = "console.log('app-abc123');"
FAVICON_SVG = '<svg xmlns="http://www.w3.org/2000/svg"></svg>'
DEEP_LINKS = ["/app/", "/app/chat", "/app/orders", "/app/anything/deep"]


@pytest.fixture
def spa_dir(tmp_path: Path) -> Path:
    """A minimal Vite-like build: index.html, a top-level public file and one hashed asset."""
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text(INDEX_HTML, encoding="utf-8")
    (root / "favicon.svg").write_text(FAVICON_SVG, encoding="utf-8")
    (root / "assets" / "app-abc123.js").write_text(ASSET_JS, encoding="utf-8")
    return root


def build_app(spa_dir: Any, **overrides: Any) -> FastAPI:
    app = create_app(make_settings(spa_dir=spa_dir, **overrides))

    async def fake_db_ok() -> health.DbStatus:
        return "ok"

    app.dependency_overrides[health.get_db_check] = lambda: fake_db_ok
    return app


async def make_client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.fixture
async def client(spa_dir: Path) -> AsyncIterator[AsyncClient]:
    async with await make_client(build_app(spa_dir)) as c:
        yield c


# ---- AC4: deep links, assets, HEAD, traversal ----


@pytest.mark.parametrize("path", DEEP_LINKS)
async def test_deep_links_return_the_index(client: AsyncClient, path: str) -> None:
    response = await client.get(path)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.text == INDEX_HTML


async def test_hashed_asset_is_served(client: AsyncClient) -> None:
    response = await client.get("/app/assets/app-abc123.js")

    assert response.status_code == 200
    assert response.text == ASSET_JS


async def test_top_level_public_file_is_served(client: AsyncClient) -> None:
    response = await client.get("/app/favicon.svg")

    assert response.status_code == 200
    assert response.text == FAVICON_SVG


async def test_missing_asset_is_a_json_404_not_the_index(client: AsyncClient) -> None:
    response = await client.get("/app/assets/missing.js")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"detail": "Not Found"}


async def test_head_on_a_deep_link_is_200(client: AsyncClient) -> None:
    response = await client.head("/app/chat")

    assert response.status_code == 200
    assert response.content == b""


@pytest.mark.parametrize(
    "path",
    [
        "/app/..%2f..%2fpyproject.toml",
        "/app/%2e%2e/%2e%2e/pyproject.toml",
        "/app/assets/..%2f..%2f..%2fpyproject.toml",
    ],
)
async def test_traversal_never_reaches_another_file(
    client: AsyncClient, spa_dir: Path, path: str
) -> None:
    # A file the traversal would reach if a path were built from the request.
    (spa_dir.parent / "pyproject.toml").write_text("SECRET-ISH", encoding="utf-8")

    response = await client.get(path)

    assert "SECRET-ISH" not in response.text
    if response.status_code == 200:
        assert response.text == INDEX_HTML


# ---- AC5: the SPA never masks the API ----


@pytest.mark.parametrize("path", ["/nope", "/orders/does-not-exist-route/x"])
async def test_paths_outside_app_keep_the_json_404(client: AsyncClient, path: str) -> None:
    response = await client.get(path)

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert response.text != INDEX_HTML


async def test_post_to_a_deep_link_is_405_not_the_index(client: AsyncClient) -> None:
    response = await client.post("/app/chat")

    assert response.status_code == 405
    assert response.text != INDEX_HTML


def concrete_path(template: str) -> str:
    """Fill each {param} with a sample value, so the path can be requested."""
    return re.sub(r"\{[^}]+\}", "x1", template)


def api_operations() -> list[tuple[str, str]]:
    """Every (method, path) the API publishes, read from its OpenAPI schema.

    The schema is public and stable; FastAPI's internal route classes are not.
    """
    schema = create_app(make_settings(app_database_url=None)).openapi()
    return sorted(
        (method.upper(), path)
        for path, operations in schema["paths"].items()
        for method in operations
        if not path.startswith("/app")
    )


@pytest.mark.parametrize(("method", "template"), api_operations())
async def test_every_api_route_answers_the_same_with_and_without_the_spa(
    spa_dir: Path, method: str, template: str
) -> None:
    # No database and no cookies: each route answers from its own checks (401, 403, 422, ...),
    # so the same answer from both apps means the same route handled the request.
    path = concrete_path(template)
    responses = []
    for value in (None, spa_dir):
        app = build_app(value, app_database_url=None)
        async with await make_client(app) as c:
            responses.append(await c.request(method, path))
    without_spa, with_spa = responses

    assert with_spa.status_code == without_spa.status_code
    assert with_spa.headers.get("content-type") == without_spa.headers.get("content-type")
    assert with_spa.text != INDEX_HTML


# ---- AC6: relative redirects to /app/ ----


@pytest.mark.parametrize("path", ["/", "/app"])
async def test_root_and_bare_app_redirect_to_app_slash(client: AsyncClient, path: str) -> None:
    response = await client.get(path, follow_redirects=False)

    assert response.status_code == 307
    # Relative: behind Caddy the request scheme is http, so an absolute URL would leave HTTPS.
    assert response.headers["location"] == "/app/"


# ---- AC7: cache headers ----


@pytest.mark.parametrize("path", ["/app/", "/app/chat", "/app/favicon.svg"])
async def test_index_and_top_level_files_are_not_cached(client: AsyncClient, path: str) -> None:
    response = await client.get(path)

    assert response.headers["cache-control"] == "no-cache"


async def test_hashed_assets_are_immutable(client: AsyncClient) -> None:
    response = await client.get("/app/assets/app-abc123.js")

    assert "immutable" in response.headers["cache-control"]


# ---- AC8: no SPA configured ----


@pytest.mark.parametrize("setting", [None, "", "missing"])
async def test_without_a_built_spa_the_api_still_works(tmp_path: Path, setting: str | None) -> None:
    value: Any = tmp_path / "does-not-exist" if setting == "missing" else setting
    async with await make_client(build_app(value)) as c:
        health_response = await c.get("/health")
        spa_response = await c.get("/app/chat")

    assert health_response.status_code == 200
    assert spa_response.status_code == 404


def test_blank_spa_dir_means_not_configured() -> None:
    assert make_settings(spa_dir="").spa_dir is None


def test_spa_dir_without_index_logs_one_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        create_app(make_settings(spa_dir=tmp_path))

    assert any("SPA_DIR" in record.getMessage() for record in caplog.records)


def test_spa_is_built_only_with_an_index(spa_dir: Path, tmp_path: Path) -> None:
    assert spa_is_built(spa_dir)
    assert not spa_is_built(None)
    assert not spa_is_built(tmp_path / "empty")
