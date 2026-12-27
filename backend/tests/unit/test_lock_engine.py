"""`build_lock_engine` never raises: a bad URL must not stop the app from starting (R26).

It mirrors `db.engine.open_database`: the app boots, `/health` reports the problem, and chat
answers 503 because there is no lock engine.
"""

import logging

import pytest
from pydantic import SecretStr

from support.settings import make_settings
from supportops.chat.lock import build_lock_engine


def test_a_bad_database_url_gives_none_and_logs_only_the_class(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "not-a-url-with-password-hunter2"  # noqa: S105 - a fake value
    settings = make_settings(app_database_url=SecretStr(secret))

    with caplog.at_level(logging.WARNING):
        engine = build_lock_engine(settings)

    assert engine is None
    assert "hunter2" not in caplog.text and secret not in caplog.text
    assert "ArgumentError" in caplog.text


def test_no_database_url_gives_none() -> None:
    assert build_lock_engine(make_settings(app_database_url=None)) is None
