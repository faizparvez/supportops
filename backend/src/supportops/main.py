"""FastAPI application factory and ASGI entrypoint (`supportops.main:app`)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from supportops.api import health
from supportops.config import get_settings
from supportops.db.engine import get_engine


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Close the DB pool on shutdown so connections are not left open on Neon."""
    yield
    engine = get_engine()
    if engine is not None:
        await engine.dispose()


def create_app() -> FastAPI:
    """Build the app; a factory keeps tests free to create fresh instances."""
    settings = get_settings()
    app = FastAPI(title="SupportOps API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,  # the auth cookie (ADR-0012) needs this from M1 on
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health.router)
    return app


app = create_app()
