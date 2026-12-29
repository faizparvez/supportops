"""FastAPI application factory and ASGI entrypoint (`supportops.main:app`)."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from datetime import timedelta

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.api import activity, approvals, auth, chat, demo, documents, health, orders, spike
from supportops.api.spa import mount_spa, spa_is_built
from supportops.auth.dependencies import require_csrf
from supportops.chat.lock import build_lock_engine
from supportops.chat.services import ChatServices
from supportops.clock import Clock, get_clock
from supportops.config import Settings, get_settings
from supportops.db.engine import Database, open_database
from supportops.demo.cleanup import cleanup_loop
from supportops.graph.runner import GraphRunner, open_graph_runner
from supportops.jobs.worker import Worker
from supportops.retrieval.models import ModelCache

logger = logging.getLogger(__name__)

WorkerFactory = Callable[[AsyncEngine], Worker]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Run the memory spike (if enabled) before serving; the demo cleanup and, when enabled,
    the ingestion worker while serving."""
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
    # The runner owns the checkpoint pool, so it opens before the tasks that may use it and
    # closes after them. Tests that pass their own runner keep it.
    async with AsyncExitStack() as stack:
        if app.state.graph_runner is None:
            app.state.graph_runner = await stack.enter_async_context(open_graph_runner(settings))
            if app.state.graph_runner is None:
                logger.warning("CHECKPOINT_DATABASE_URL is not set; chat answers 503")
        # Not awaited, so a slow or failing first run can't delay startup or /health (R34). The
        # variable also keeps the task alive: asyncio itself only holds a weak reference.
        cleanup = asyncio.create_task(
            cleanup_loop(
                database.engine,
                timedelta(minutes=settings.cleanup_interval_minutes),
                app.state.graph_runner,
            ),
            name="demo-cleanup",
        )
        tasks = [cleanup]
        if settings.worker_in_process:
            # The model loads on the first job, not here, so startup stays fast (R13, R28).
            # The default worker gets its embedder from the shared cache, so the chat and the worker
            # hold one copy of bge-small between them.
            models: ModelCache = app.state.models
            factory: WorkerFactory = app.state.worker_factory or (
                lambda e: Worker(e, settings, embedder_factory=models.embedder)
            )
            app.state.worker = factory(database.engine)
            tasks.append(
                asyncio.create_task(app.state.worker.run_forever(), name="ingestion-worker")
            )
        yield
        # Stop the tasks first: they may be using connections from the pool that is closed next.
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
        # Close the DB pool so connections are not left open on Neon.
        await database.engine.dispose()
        if app.state.lock_engine is not None:
            await app.state.lock_engine.dispose()


def create_app(
    settings: Settings | None = None,
    *,
    worker_factory: WorkerFactory | None = None,
    chat_services: ChatServices | None = None,
    graph_runner: GraphRunner | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    """Build the app. Tests pass their own Settings, a worker with a fake embedder, chat
    services over fake models, a graph runner, and a frozen clock for limits that reset at a
    set time."""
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
    app.state.worker_factory = worker_factory
    # Cheap to build: models load on first use, in a thread (spec 04, R14).
    app.state.models = ModelCache(settings)
    # Set by the lifespan when the worker runs; the upload route wakes it (R23).
    app.state.worker = None
    # None means "build the real ones on the first chat request" (api/chat.py).
    app.state.chat_services = chat_services
    # None means "the lifespan opens one from CHECKPOINT_DATABASE_URL", or chat answers 503.
    app.state.graph_runner = graph_runner
    # Lock connections come from their own pool-less engine (chat/lock.py); None without a database.
    app.state.lock_engine = build_lock_engine(settings)
    if clock is not None:
        frozen = clock
        app.dependency_overrides[get_clock] = lambda: frozen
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
    app.include_router(chat.router)
    app.include_router(approvals.router)
    app.include_router(activity.router)
    # FastAPI stops reading a larger body and answers 413, before any multipart parsing (R9).
    app.include_router(
        documents.router,
        max_body_size=settings.max_upload_bytes + documents.MULTIPART_OVERHEAD_BYTES,
    )
    if settings.spike_enabled:
        # Not mounted at all when off, so /spike is a plain 404 (R10).
        app.include_router(spike.router)
    # Last, after every API route: the SPA's routes all sit under /app, and registering them
    # after the API keeps any API path from being answered by them (spec 05, R5).
    if settings.spa_dir is not None and spa_is_built(settings.spa_dir):
        mount_spa(app, settings.spa_dir)
    elif settings.spa_dir is not None:
        logger.warning("SPA_DIR is set but has no index.html: the SPA is not served")
    return app


app = create_app()
