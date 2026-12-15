"""Application settings, read from environment variables (and `.env` in development)."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed config so a missing or malformed variable fails at startup, not mid-request."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    # SQLAlchemy URL using the psycopg 3 driver, e.g. postgresql+psycopg://user:pw@host/db.
    # Optional so the API can boot (and report "not_configured") before a database exists.
    database_url: str | None = None
    # Only the test suite reads this (backend/tests/conftest.py): a separate Neon `test` branch,
    # so tests that migrate up/down can never touch the dev database.
    test_database_url: str | None = None
    cors_origins: list[str] = ["http://localhost:5173"]

    # M0b memory spike (docs/specs/01-...): off by default so normal startup never loads models.
    spike_enabled: bool = False
    # The MiniLM-L6 cross-encoder is the optional RAM cost (ADR-0010), so it has its own flag.
    reranker_enabled: bool = True
    # Where fastembed models live; the image bakes them into /app/.models.
    models_dir: Path = Path(".models")
    # Caps onnxruntime threads (ADR-0009); Render free has 0.1 CPU, so production sets 1.
    onnx_threads: int = Field(default=4, ge=1)
    # Commit SHA baked in by the image build, so /spike can say which build was measured.
    git_sha: str | None = None

    @field_validator("database_url", "test_database_url", mode="before")
    @classmethod
    def empty_is_none(cls, value: object) -> object:
        """`DATABASE_URL=` (blank, as in .env.example) means "not configured", not an empty URL."""
        return None if value == "" else value


@lru_cache
def get_settings() -> Settings:
    """Return one shared Settings instance; FastAPI dependencies and tests can override it."""
    return Settings()
