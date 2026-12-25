"""The database handle: which URL it uses, and that a bad one never stops the app (R9, AC10)."""

import logging
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncEngine

from support.settings import make_settings
from supportops.db.engine import (
    CONNECT_TIMEOUT_SECONDS,
    Database,
    build_engine,
    open_database,
    require_engine,
    to_libpq_url,
)

APP_URL = "postgresql+psycopg://supportops_app:hunter2pw@db.invalid.example/appdb"
OWNER_URL = "postgresql+psycopg://owner:hunter2pw@db.invalid.example/appdb"


def request_with(database: Database) -> Any:
    """The only part of a Request that require_engine reads."""
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(database=database)))


def test_to_libpq_url() -> None:
    url = "postgresql+psycopg://user:s3cret@ep-x.neon.tech/supportops?sslmode=require"

    assert to_libpq_url(url) == "postgresql://user:s3cret@ep-x.neon.tech/supportops?sslmode=require"


def test_open_database_uses_the_app_url() -> None:
    database = open_database(make_settings(app_database_url=APP_URL, database_url=OWNER_URL))

    assert isinstance(database.engine, AsyncEngine)
    assert database.engine.url.username == "supportops_app"
    assert database.config_error is False


@pytest.mark.parametrize("app_url", [None, ""])
def test_open_database_without_app_url_is_not_configured(app_url: str | None) -> None:
    assert open_database(make_settings(app_database_url=app_url, database_url=None)) == Database(
        engine=None, config_error=False
    )


# AC10 (R9: never fall back to the owner, which could skip RLS)
def test_open_database_never_falls_back_to_the_owner_url() -> None:
    database = open_database(make_settings(app_database_url=None, database_url=OWNER_URL))

    assert database == Database(engine=None, config_error=False)


@pytest.mark.parametrize(
    "url", ["not a url hunter2pw", "nosuchdb+driver://u:hunter2pw@db.invalid.example/x"]
)
def test_unusable_url_is_a_config_error_logged_without_the_url(
    url: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG, logger="supportops.db.engine"):
        database = open_database(make_settings(app_database_url=url))

    assert database == Database(engine=None, config_error=True)
    assert [r.levelname for r in caplog.records] == ["ERROR"]
    assert "Error" in caplog.text, "the exception class is named"
    assert "hunter2pw" not in caplog.text


def test_build_engine_hides_parameters_and_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    """hide_parameters keeps emails and hashes out of tracebacks; timeouts end dead connections."""
    seen: dict[str, Any] = {}
    monkeypatch.setattr(
        "supportops.db.engine.create_async_engine", lambda url, **kw: seen.update(url=url, **kw)
    )

    build_engine(APP_URL)

    assert seen["hide_parameters"] is True
    assert seen["pool_pre_ping"] is True
    # 10 s: a cold Neon compute took 2.1 s on the VM, too close to the old 3 s. TCP keepalives and
    # tcp_user_timeout make a silently dropped connection fail in about 10 s instead of hanging.
    assert CONNECT_TIMEOUT_SECONDS == 10
    assert seen["connect_args"] == {
        "connect_timeout": 10,
        "keepalives": 1,
        "keepalives_idle": 60,
        "keepalives_interval": 10,
        "keepalives_count": 3,
        "tcp_user_timeout": 10000,
    }


def test_require_engine_returns_the_apps_engine() -> None:
    database = open_database(make_settings(app_database_url=APP_URL))

    assert require_engine(request_with(database)) is database.engine


@pytest.mark.parametrize("config_error", [False, True])
def test_require_engine_gives_503_without_an_engine(config_error: bool) -> None:
    with pytest.raises(HTTPException) as caught:
        require_engine(request_with(Database(engine=None, config_error=config_error)))

    assert caught.value.status_code == 503
    assert caught.value.detail == "Service unavailable"
