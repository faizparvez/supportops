"""FastAPI application factory and ASGI entrypoint (`supportops.main:app`)."""

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import ArgumentError

from supportops.api import health, spike
from supportops.config import Settings, get_settings
from supportops.db.engine import get_engine


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Run the memory spike once before serving (if enabled); dispose the DB pool on shutdown."""
    started = time.perf_counter()
    settings: Settings = app.state.settings
    if settings.spike_enabled:
        # Lazy import: the runner pulls in the heavy libraries, which must stay out of the
        # process entirely when the spike is off (R10).
        from supportops.spike.runner import run_spike

        app.state.spike_report = await run_spike(settings, started)
    yield
    # Close the DB pool so connections are not left open on Neon. A malformed DATABASE_URL means
    # no engine was ever built (it raises here too), so there is nothing to close.
    try:
        engine = get_engine()
    except ArgumentError:
        return
    if engine is not None:
        await engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the app; tests pass their own Settings instead of mutating the cached one."""
    settings = settings or get_settings()
    app = FastAPI(title="SupportOps API", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins or [],
        allow_credentials=True,  # the auth cookie (ADR-0012) needs this from M1 on
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health.router)
    if settings.spike_enabled:
        # Not mounted at all when off, so /spike is a plain 404 (R10).
        app.include_router(spike.router)
    return app


app = create_app()
