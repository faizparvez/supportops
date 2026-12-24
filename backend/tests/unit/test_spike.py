"""Spike on/off, caching and error sanitising (AC8-AC10). Fakes only: no model is loaded (R17)."""

import os
import subprocess
import sys
from collections import Counter
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from supportops.api import health
from supportops.config import Settings
from supportops.main import create_app
from supportops.spike import runner, steps

FAKE_DB_URL = "postgresql+psycopg://user:pw@db.example/app"
# R31 (spec 03): the ingestion libraries load only inside the worker's functions.
HEAVY_MODULES = (
    "fastembed",
    "onnxruntime",
    "pypdf",
    "langchain_text_splitters",
    "langchain_core",
    # Spec 04, AC10: the provider packages load only when the first chat turn builds the chain.
    "langchain_groq",
    "langchain_google_genai",
    "spacy",
    "presidio_analyzer",
    "langgraph",
)


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    """Replace every step with a counting fake, so the spike runs in milliseconds."""
    counter: Counter[str] = Counter()

    def counting(name: str, result: Any = None) -> Callable[..., Any]:
        def fake(*_args: Any, **_kwargs: Any) -> Any:
            counter[name] += 1
            return result

        return fake

    async def fake_db(_url: str) -> None:
        counter["db_round_trip"] += 1

    for name, result in [
        ("import_libraries", None),
        ("build_graph", object()),
        ("build_analyzer", object()),
        ("build_embedder", object()),
        ("build_reranker", object()),
        ("build_llm_clients", (object(), object())),
        ("embed_once", 384),
        ("rerank_once", [0.9, 0.1]),
        ("analyze_once", 2),
    ]:
        monkeypatch.setattr(steps, name, counting(name, result))
    monkeypatch.setattr(steps, "db_round_trip", fake_db)
    monkeypatch.setattr(runner, "SETTLE_SECONDS", 0)
    return counter


def spike_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {"spike_enabled": True, "app_database_url": FAKE_DB_URL}
    values.update(overrides)
    return Settings(**values)


async def fake_db_ok() -> health.DbStatus:
    return "ok"


async def serve(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Run the lifespan (ASGITransport doesn't) and yield a client bound to the app."""
    app.dependency_overrides[health.get_db_check] = lambda: fake_db_ok
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c,
    ):
        yield c


async def test_spike_disabled_returns_404() -> None:
    app = create_app(Settings(spike_enabled=False))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        response = await c.get("/spike")

    assert response.status_code == 404


def test_spike_off_imports_no_heavy_modules(tmp_path: Path) -> None:
    """R10: with the spike off, building the app must not import any heavy library.

    A subprocess gives a clean `sys.modules`; other tests in this process may import them.
    """
    code = (
        "import sys\n"
        "from supportops.main import create_app\n"
        "create_app()\n"
        f"print(','.join(m for m in {HEAVY_MODULES!r} if m in sys.modules))\n"
    )
    env = {k: v for k, v in os.environ.items() if k != "SPIKE_ENABLED"}

    result = subprocess.run(  # noqa: S603 - fixed argv: this interpreter and a constant script
        [sys.executable, "-c", code],
        cwd=tmp_path,  # no .env here
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ""


async def test_spike_step_error_is_sanitised(
    calls: Counter[str], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """R11: the exception message (here a DSN with a password) stays in the server log."""

    async def failing_db(_url: str) -> None:
        raise RuntimeError("postgresql://user:secret@db.example/x")

    monkeypatch.setattr(steps, "db_round_trip", failing_db)
    app = create_app(spike_settings())

    async for c in serve(app):
        spike = await c.get("/spike")
        health_response = await c.get("/health")

    assert spike.status_code == 200
    db_step = spike.json()["steps"]["db"]
    assert db_step["status"] == "error"
    assert db_step["error"] == "RuntimeError"
    assert "secret@db.example" not in spike.text
    assert health_response.status_code == 200
    assert "postgresql://user:secret@db.example/x" in caplog.text


async def test_malformed_database_url_is_a_db_step_error(calls: Counter[str]) -> None:
    """R11: an unparseable APP_DATABASE_URL is the db step's error, and the app still serves.

    /health uses the real check_db here (not the fake), so it parses the same bad URL.
    """
    app = create_app(spike_settings(app_database_url="not a url"))

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c,
    ):
        spike = await c.get("/spike")
        health_response = await c.get("/health")

    assert spike.status_code == 200
    db_step = spike.json()["steps"]["db"]
    assert db_step["status"] == "error"
    assert db_step["error"] == "ArgumentError"  # class name only (R11)
    assert "not a url" not in spike.text
    assert calls["db_round_trip"] == 0
    assert health_response.status_code == 200
    assert health_response.json() == {"status": "ok", "db": "error"}


async def test_spike_report_is_cached(calls: Counter[str]) -> None:
    """R9: the spike runs once at startup; GET /spike only reads the cached report."""
    app = create_app(spike_settings())

    async for c in serve(app):
        first = await c.get("/spike")
        second = await c.get("/spike")

    assert first.status_code == 200
    assert first.json() == second.json()
    assert set(calls) == {
        "import_libraries",
        "build_graph",
        "build_analyzer",
        "build_embedder",
        "build_reranker",
        "build_llm_clients",
        "embed_once",
        "rerank_once",
        "analyze_once",
        "db_round_trip",
    }
    assert all(count == 1 for count in calls.values()), calls
    body = first.json()
    assert all(s["status"] == "ok" for s in [*body["init"].values(), *body["steps"].values()])


async def test_reranker_disabled_skips_rerank(calls: Counter[str]) -> None:
    app = create_app(spike_settings(reranker_enabled=False))

    async for c in serve(app):
        body = (await c.get("/spike")).json()

    assert body["reranker_enabled"] is False
    assert body["init"]["reranker"] == {"status": "skipped", "duration_ms": None, "error": None}
    assert body["steps"]["rerank"]["status"] == "skipped"
    assert calls["build_reranker"] == 0
    assert calls["rerank_once"] == 0


def test_model_ids_match_download_script() -> None:
    """The image bakes what download_models.sh fetches; it must be what the spike loads."""
    script = (Path(__file__).parents[3] / "scripts" / "download_models.sh").read_text("utf-8")

    assert f'EMBED_MODEL="{steps.EMBED_MODEL}"' in script
    assert f'RERANK_MODEL="{steps.RERANK_MODEL}"' in script
