"""Serve the built SPA under /app, from the same origin as the API (spec 05: R4-R8, ADR-0024).

Same origin means no CORS and first-party cookies in production. The SPA lives under its own
prefix so it can never mask an API path (R5): every route here starts with /app, except the
redirect from "/".
"""

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

SPA_PREFIX = "/app"
INDEX_CACHE_CONTROL = "no-cache"
ASSET_CACHE_CONTROL = "public, max-age=31536000, immutable"


def spa_is_built(spa_dir: Path | None) -> bool:
    """True when spa_dir holds a built index.html; the only condition for serving the SPA (R8)."""
    return spa_dir is not None and (spa_dir / "index.html").is_file()


class ImmutableStaticFiles(StaticFiles):
    """StaticFiles that marks every file long-lived (R7).

    Vite puts a content hash in each asset name, so a changed file gets a new name and a
    browser never needs to ask for the old one again.
    """

    def file_response(
        self,
        full_path: str | os.PathLike[str],
        stat_result: os.stat_result,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        response.headers["Cache-Control"] = ASSET_CACHE_CONTROL
        return response


def mount_spa(app: FastAPI, spa_dir: Path) -> None:
    """Serve the built SPA under /app, from the same origin as the API (ADR-0024, R4-R7).

    Call it after every API router: Starlette matches routes in registration order.
    """
    index = spa_dir / "index.html"
    # Read once at startup. A request path is only ever looked up in this set, never joined
    # onto spa_dir, so "../" can't reach a file outside the build.
    top_level_files = {entry.name for entry in spa_dir.iterdir() if entry.is_file()}

    # Hashed bundles. A missing one is StaticFiles' JSON 404, never the index (R5).
    app.mount(
        f"{SPA_PREFIX}/assets",
        ImmutableStaticFiles(directory=spa_dir / "assets", check_dir=False),
        name="spa-assets",
    )

    # HEAD is listed because FastAPI doesn't add it to a GET route on its own.
    @app.api_route(f"{SPA_PREFIX}/{{path:path}}", methods=["GET", "HEAD"], include_in_schema=False)
    async def spa_page(path: str) -> Response:
        """A top-level public file (favicon.svg), or the index for any client-side route."""
        if path in top_level_files:
            return FileResponse(spa_dir / path, headers={"Cache-Control": INDEX_CACHE_CONTROL})
        return FileResponse(
            index, media_type="text/html", headers={"Cache-Control": INDEX_CACHE_CONTROL}
        )

    # A relative Location, built by hand. redirect_slashes would build an absolute URL from the
    # request, whose scheme behind Caddy (with --no-proxy-headers) is http, leaving HTTPS.
    async def to_spa_root() -> Response:
        return RedirectResponse(f"{SPA_PREFIX}/", status_code=307)

    redirect: dict[str, Any] = {"methods": ["GET", "HEAD"], "include_in_schema": False}
    app.add_api_route("/", to_spa_root, **redirect)
    app.add_api_route(SPA_PREFIX, to_spa_root, **redirect)
