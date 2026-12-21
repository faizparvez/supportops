"""`python -m supportops.jobs` refuses the owner URL and opens nothing without the app role
(spec 03, R13, R14; AC18)."""

import re
from pathlib import Path

import pytest

import supportops.jobs
from support.settings import make_settings
from supportops.jobs import __main__ as command

OWNER_URL = "postgresql+psycopg://owner:pw@db.example/app"


def test_without_app_database_url_it_exits_1_and_builds_no_engine(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def must_not_run(*args: object, **kwargs: object) -> None:
        raise AssertionError("an engine was built")

    monkeypatch.setattr(command, "open_database", must_not_run)
    settings = make_settings(database_url=OWNER_URL, app_database_url=None)

    assert command.main(["--drain"], settings) == 1

    err = capsys.readouterr().err
    assert err == (
        "The worker needs APP_DATABASE_URL (the app role); it never uses DATABASE_URL.\n"
    )


def test_the_jobs_package_only_reads_the_app_database_url() -> None:
    """The owner URL bypasses RLS on Neon, so no worker code may even mention it."""
    package = Path(supportops.jobs.__file__).parent
    owner_uses = [
        f"{path.name}:{number}"
        for path in package.rglob("*.py")
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if re.search(r"(?<!app_)database_url", line, flags=re.IGNORECASE)
        and "never uses DATABASE_URL" not in line
    ]

    assert owner_uses == []
