"""FastAPI application factory and ASGI entrypoint (`supportops.main:app`)."""

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import timedelta

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from supportops.api import auth, demo, health, orders, spike
from supportops.auth.dependencies import require_csrf
from supportops.config import Settings, get_settings
from supportops.db.engine import Database, open_database
from supportops.demo.cleanup import cleanup_loop


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Run the memory spike (if enabled) before serving, and the demo cleanup while serving."""
    started = time.perf_counter()
    settings: Settings = app.state.settings
    if settings.spike_enabled:
        # Lazy import: the runner pulls in the heavy libraries, which must stay out of the
        # process entirely when the spike is off (R10).
        from supportops.spike.runner import run_spike

        app.state.spike_report = await run_spike(settings, started)
    database: Database = app.state.database
    if database.engine is None:
        yield
        return
    # Not awaited, so a slow or failing first run can't delay startup or /health (R34). The
    # variable also keeps the task alive: asyncio itself only holds a weak reference.
    cleanup = asyncio.create_task(
        cleanup_loop(database.engine, timedelta(minutes=settings.cleanup_interval_minutes)),
        name="demo-cleanup",
    )
    yield
    # Stop the task first: it may be using a connection from the pool that is closed next.
    cleanup.cancel()
    with suppress(asyncio.CancelledError):
        await cleanup
    # Close the DB pool so connections are not left open on Neon.
    await database.engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the app; tests pass their own Settings instead of mutating the cached one."""
    settings = settings or get_settings()
    app = FastAPI(
        title="SupportOps API",
        version="0.1.0",
        lifespan=lifespan,
        dependencies=[Depends(require_csrf)],  # on every route, so a new one can't forget it
    )
    app.state.settings = settings
    # Built from this app's own settings, so two apps never share a database by accident (R39).
    app.state.database = open_database(settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins or [],
        allow_credentials=True,  # the auth cookie (ADR-0012) needs this from M1 on
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(demo.router)
    app.include_router(orders.router)
    if settings.spike_enabled:
        # Not mounted at all when off, so /spike is a plain 404 (R10).
        app.include_router(spike.router)
    return app


app = create_app()
