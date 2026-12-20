"""Acceptance tests for spec 01 (M0b memory spike): the in-process behaviour of the spike.

Expected results come from docs/specs/01-m0b-memory-spike-render-deploy/spec.md and the
interfaces in design.md. Every heavy step is replaced by a recording fake, so no model is
loaded and nothing touches the network (R17, AC15).

AC5:  test_spike_reranker_on_reports_every_step_ok_with_duration
AC6:  test_spike_reranker_off_skips_rerank_and_keeps_other_steps_ok
AC7:  test_spike_report_has_final_memory_fields,
      test_spike_memory_values_come_from_the_memory_readers,
      test_spike_memory_unavailable_is_null_not_error
AC8:  test_get_spike_repeatedly_never_reruns_steps
AC9:  test_get_spike_with_default_settings_returns_404,
      test_spike_off_lifespan_runs_no_step,
      test_spike_off_process_imports_no_heavy_library
AC10: test_spike_step_exception_is_reported_by_class_name_only,
      test_spike_step_exception_details_are_logged_on_server,
      test_spike_failed_build_marks_dependent_workload_step_error
AC11: test_settings_defaults_match_spec, test_env_example_documents_each_spike_variable
R5/R6: test_spike_passes_models_dir_and_onnx_threads_to_model_builders,
       test_spike_db_step_uses_database_url
R9:  test_spike_report_includes_git_sha
R7 / design error table: test_spike_without_database_url_skips_db_step
Security (synthetic input only): test_spike_sample_text_uses_only_reserved_example_email
"""

import os
import re
import subprocess
import sys
from collections import Counter
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from supportops.api import health
from supportops.config import Settings
from supportops.main import create_app
from supportops.spike import memory, runner, steps

REPO_ROOT = Path(__file__).resolve().parents[3]
FAKE_DSN = "postgresql+psycopg://spike_user:hunter2pw@db.invalid.example/appdb"
LEAKY_MESSAGE = "could not connect to postgresql://spike_user:hunter2pw@db.invalid.example/appdb"

INIT_KEYS = {"imports", "graph", "presidio", "embedder", "reranker", "llm_clients"}
STEP_KEYS = {"embed", "rerank", "presidio_analyze", "db"}
MEMORY_FIELDS = (
    "rss_after_imports_mib",
    "rss_after_models_mib",
    "rss_steady_mib",
    "rss_peak_mib",
)
CGROUP_FIELDS = ("cgroup_current_mib", "cgroup_peak_mib", "cgroup_limit_mib")

# step function name -> (report section, report key), from design.md "Spike report".
STEP_LOCATIONS: dict[str, tuple[str, str]] = {
    "import_libraries": ("init", "imports"),
    "build_graph": ("init", "graph"),
    "build_analyzer": ("init", "presidio"),
    "build_embedder": ("init", "embedder"),
    "build_reranker": ("init", "reranker"),
    "build_llm_clients": ("init", "llm_clients"),
    "embed_once": ("steps", "embed"),
    "rerank_once": ("steps", "rerank"),
    "analyze_once": ("steps", "presidio_analyze"),
    "db_round_trip": ("steps", "db"),
}


class LeakyDatabaseError(Exception):
    """A made-up exception whose message carries a DSN, like a real driver error would."""


@dataclass
class Recorder:
    """What the fake steps saw: call counts and the arguments of the interesting calls."""

    calls: Counter[str] = field(default_factory=Counter)
    builder_args: dict[str, tuple[Any, Any]] = field(default_factory=dict)
    db_urls: list[str] = field(default_factory=list)


@pytest.fixture(autouse=True)
def no_spike_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the developer's shell from changing what these tests construct."""
    for name in ("SPIKE_ENABLED", "RERANKER_ENABLED", "MODELS_DIR", "ONNX_THREADS", "GIT_SHA"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def fake_steps(monkeypatch: pytest.MonkeyPatch) -> Recorder:
    """Replace every spike step with a fast recording fake and drop the settle delay."""
    rec = Recorder()

    def simple(name: str, result: Any) -> Callable[..., Any]:
        def fake(*_args: Any, **_kwargs: Any) -> Any:
            rec.calls[name] += 1
            return result

        return fake

    def builder(name: str) -> Callable[..., Any]:
        def fake(models_dir: Any, threads: Any) -> Any:
            rec.calls[name] += 1
            rec.builder_args[name] = (models_dir, threads)
            return object()

        return fake

    async def fake_db(libpq_url: str) -> None:
        rec.calls["db_round_trip"] += 1
        rec.db_urls.append(libpq_url)

    for name, result in [
        ("import_libraries", None),
        ("build_graph", object()),
        ("build_analyzer", object()),
        ("build_llm_clients", (object(), object())),
        ("embed_once", 384),
        ("rerank_once", [0.9, 0.1]),
        ("analyze_once", 2),
    ]:
        monkeypatch.setattr(steps, name, simple(name, result))
    monkeypatch.setattr(steps, "build_embedder", builder("build_embedder"))
    monkeypatch.setattr(steps, "build_reranker", builder("build_reranker"))
    monkeypatch.setattr(steps, "db_round_trip", fake_db)
    monkeypatch.setattr(runner, "SETTLE_SECONDS", 0)
    return rec


def make_settings(**overrides: Any) -> Settings:
    """Spike-on settings with every relevant value explicit (no .env influence)."""
    values: dict[str, Any] = {
        "spike_enabled": True,
        "reranker_enabled": True,
        "app_database_url": FAKE_DSN,
        "git_sha": None,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


async def fake_db_ok() -> health.DbStatus:
    return "ok"


async def serve(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Run the app's lifespan (ASGITransport doesn't) and yield a client bound to it."""
    app.dependency_overrides[health.get_db_check] = lambda: fake_db_ok
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield client


async def get_report(settings: Settings) -> dict[str, Any]:
    async for client in serve(create_app(settings)):
        response = await client.get("/spike")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


# AC5
async def test_spike_reranker_on_reports_every_step_ok_with_duration(fake_steps: Recorder) -> None:
    body = await get_report(make_settings(reranker_enabled=True))

    assert body["reranker_enabled"] is True
    assert set(body["init"]) == INIT_KEYS
    assert set(body["steps"]) == STEP_KEYS
    for section in ("init", "steps"):
        for name, step in body[section].items():
            assert step["status"] == "ok", f"{section}.{name}: {step}"
            assert is_number(step["duration_ms"]), f"{section}.{name} has no duration"
            assert step["duration_ms"] >= 0
            assert step["error"] is None


# AC6
async def test_spike_reranker_off_skips_rerank_and_keeps_other_steps_ok(
    fake_steps: Recorder,
) -> None:
    body = await get_report(make_settings(reranker_enabled=False))

    assert body["reranker_enabled"] is False
    assert body["steps"]["rerank"]["status"] == "skipped"
    assert body["init"]["reranker"]["status"] == "skipped"
    for name in ("embed", "presidio_analyze", "db"):
        assert body["steps"][name]["status"] == "ok", name
    assert fake_steps.calls["build_reranker"] == 0, "reranker must not be built when disabled"
    assert fake_steps.calls["rerank_once"] == 0


# AC7
async def test_spike_report_has_final_memory_fields(fake_steps: Recorder) -> None:
    body = await get_report(make_settings())

    for name in (*MEMORY_FIELDS, *CGROUP_FIELDS):
        assert name in body, f"missing field {name}"
        # On Linux these are numbers; on Windows /proc is missing, so null is allowed (R8).
        assert body[name] is None or is_number(body[name]), f"{name}={body[name]!r}"
    assert is_number(body["app_init_seconds"])
    assert body["app_init_seconds"] >= 0


# AC7
async def test_spike_memory_values_come_from_the_memory_readers(
    fake_steps: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With /proc and cgroup readings available, every memory field is numeric (CI, Render)."""
    monkeypatch.setattr(memory, "rss_mib", lambda *_a, **_k: 300.5)
    monkeypatch.setattr(memory, "peak_rss_mib", lambda *_a, **_k: 410.2)
    monkeypatch.setattr(memory, "cgroup_mib", lambda *_a, **_k: 512.0)

    body = await get_report(make_settings())

    for name in MEMORY_FIELDS:
        assert is_number(body[name]), f"{name} should be numeric, got {body[name]!r}"
    assert body["rss_peak_mib"] == 410.2
    for name in CGROUP_FIELDS:
        assert body[name] == 512.0, name


# AC7 (R8: a value the platform can't provide is null, not an error)
async def test_spike_memory_unavailable_is_null_not_error(
    fake_steps: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(memory, "rss_mib", lambda *_a, **_k: None)
    monkeypatch.setattr(memory, "peak_rss_mib", lambda *_a, **_k: None)
    monkeypatch.setattr(memory, "cgroup_mib", lambda *_a, **_k: None)

    body = await get_report(make_settings())

    for name in (*MEMORY_FIELDS, *CGROUP_FIELDS):
        assert body[name] is None, name
    assert all(s["status"] == "ok" for s in body["steps"].values())


# AC8
@pytest.mark.parametrize("requests", [2, 5])
async def test_get_spike_repeatedly_never_reruns_steps(fake_steps: Recorder, requests: int) -> None:
    async for client in serve(create_app(make_settings())):
        responses = [await client.get("/spike") for _ in range(requests)]

    assert all(r.status_code == 200 for r in responses)
    bodies = [r.json() for r in responses]
    assert all(b == bodies[0] for b in bodies), "GET /spike must return the same cached report"
    assert set(fake_steps.calls) == set(STEP_LOCATIONS)
    assert all(count == 1 for count in fake_steps.calls.values()), fake_steps.calls


# AC9
async def test_get_spike_with_default_settings_returns_404() -> None:
    app = create_app(Settings(_env_file=None))  # type: ignore[call-arg]

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/spike")

    assert response.status_code == 404


# AC9
async def test_spike_off_lifespan_runs_no_step(fake_steps: Recorder) -> None:
    async for client in serve(create_app(make_settings(spike_enabled=False))):
        spike = await client.get("/spike")
        health_response = await client.get("/health")

    assert spike.status_code == 404
    assert health_response.status_code == 200
    assert sum(fake_steps.calls.values()) == 0, f"spike off but steps ran: {fake_steps.calls}"


# AC9
@pytest.mark.parametrize("spike_env", [None, "false"], ids=["unset", "false"])
def test_spike_off_process_imports_no_heavy_library(tmp_path: Path, spike_env: str | None) -> None:
    """A clean interpreter builds the app and runs its lifespan; no heavy library may load."""
    heavy = ("fastembed", "spacy", "presidio_analyzer", "presidio_anonymizer", "langgraph")
    code = (
        "import asyncio, sys\n"
        "from supportops.main import create_app\n"
        "app = create_app()\n"
        "async def main():\n"
        "    async with app.router.lifespan_context(app):\n"
        "        pass\n"
        "asyncio.run(main())\n"
        f"print(','.join(m for m in {heavy!r} if m in sys.modules))\n"
    )
    # No database either, or the lifespan would start the demo cleanup against the test branch.
    unset = ("SPIKE_ENABLED", "DATABASE_URL", "APP_DATABASE_URL")
    env = {k: v for k, v in os.environ.items() if k not in unset}
    if spike_env is not None:
        env["SPIKE_ENABLED"] = spike_env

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
    assert result.stdout.strip() == "", f"heavy modules imported: {result.stdout.strip()}"


# AC10
@pytest.mark.parametrize("step_name", list(STEP_LOCATIONS))
async def test_spike_step_exception_is_reported_by_class_name_only(
    fake_steps: Recorder, monkeypatch: pytest.MonkeyPatch, step_name: str
) -> None:
    def raising(*_args: Any, **_kwargs: Any) -> Any:
        raise LeakyDatabaseError(LEAKY_MESSAGE)

    async def raising_async(*_args: Any, **_kwargs: Any) -> Any:
        raise LeakyDatabaseError(LEAKY_MESSAGE)

    is_async = step_name == "db_round_trip"
    monkeypatch.setattr(steps, step_name, raising_async if is_async else raising)
    section, key = STEP_LOCATIONS[step_name]

    async for client in serve(create_app(make_settings())):
        spike = await client.get("/spike")
        health_response = await client.get("/health")

    assert spike.status_code == 200
    step = spike.json()[section][key]
    assert step["status"] == "error"
    assert step["error"] == "LeakyDatabaseError"
    for secret_fragment in ("hunter2pw", "db.invalid.example", "could not connect", "Traceback"):
        assert secret_fragment not in spike.text, f"{secret_fragment!r} leaked into /spike"
    assert health_response.status_code == 200, "the app must keep serving after a step error"


# AC10 (R11: full details stay in the server log)
async def test_spike_step_exception_details_are_logged_on_server(
    fake_steps: Recorder, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def failing_db(_url: str) -> None:
        raise LeakyDatabaseError(LEAKY_MESSAGE)

    monkeypatch.setattr(steps, "db_round_trip", failing_db)

    await get_report(make_settings())

    assert LEAKY_MESSAGE in caplog.text


# AC10 (design error table: a workload step whose object failed to build is an error too)
@pytest.mark.parametrize(
    ("builder", "workload_key"),
    [
        ("build_embedder", "embed"),
        ("build_reranker", "rerank"),
        ("build_analyzer", "presidio_analyze"),
    ],
)
async def test_spike_failed_build_marks_dependent_workload_step_error(
    fake_steps: Recorder, monkeypatch: pytest.MonkeyPatch, builder: str, workload_key: str
) -> None:
    def raising(*_args: Any, **_kwargs: Any) -> Any:
        raise ValueError(LEAKY_MESSAGE)

    monkeypatch.setattr(steps, builder, raising)

    body = await get_report(make_settings(reranker_enabled=True))

    step = body["steps"][workload_key]
    assert step["status"] == "error"
    assert step["error"] == "InitFailed"
    other_ok = {"embed", "rerank", "presidio_analyze", "db"} - {workload_key}
    assert all(body["steps"][k]["status"] == "ok" for k in other_ok), body["steps"]


# AC11
def test_settings_defaults_match_spec() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.spike_enabled is False
    assert settings.reranker_enabled is True
    assert settings.onnx_threads == 4
    assert settings.models_dir == Path(".models")


# AC11 (R12: each variable documented with a comment)
@pytest.mark.parametrize(
    "name", ["SPIKE_ENABLED", "RERANKER_ENABLED", "MODELS_DIR", "ONNX_THREADS"]
)
def test_env_example_documents_each_spike_variable(name: str) -> None:
    lines = (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    index = next((i for i, line in enumerate(lines) if line.startswith(f"{name}=")), None)

    assert index is not None, f"{name} missing from .env.example"
    assert index > 0
    assert lines[index - 1].lstrip().startswith("#"), f"{name} has no comment above it"


# R5, R6
async def test_spike_passes_models_dir_and_onnx_threads_to_model_builders(
    fake_steps: Recorder, tmp_path: Path
) -> None:
    models_dir = tmp_path / "models"

    body = await get_report(make_settings(models_dir=models_dir, onnx_threads=2))

    for name in ("build_embedder", "build_reranker"):
        got_dir, got_threads = fake_steps.builder_args[name]
        assert Path(got_dir) == models_dir, f"{name} must load from the configured models_dir"
        assert got_threads == 2, f"{name} must get ONNX_THREADS"
    assert body["onnx_threads"] == 2


# R6, R7
async def test_spike_db_step_uses_database_url(fake_steps: Recorder) -> None:
    await get_report(make_settings())

    assert len(fake_steps.db_urls) == 1
    url = fake_steps.db_urls[0]
    assert url.startswith("postgresql://"), "psycopg needs the libpq form of APP_DATABASE_URL"
    assert "db.invalid.example/appdb" in url


# Design error table: APP_DATABASE_URL unset -> db skipped
async def test_spike_without_database_url_skips_db_step(fake_steps: Recorder) -> None:
    body = await get_report(make_settings(app_database_url=None))

    assert body["steps"]["db"]["status"] == "skipped"
    assert fake_steps.calls["db_round_trip"] == 0


# R9
@pytest.mark.parametrize("git_sha", [None, "6909ee7abc"])
async def test_spike_report_includes_git_sha(fake_steps: Recorder, git_sha: str | None) -> None:
    body = await get_report(make_settings(git_sha=git_sha))

    assert body["git_sha"] == git_sha


# Security: synthetic input only (no real personal data)
def test_spike_sample_text_uses_only_reserved_example_email() -> None:
    emails = re.findall(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)", steps.SAMPLE_TEXT)

    assert emails, "the Presidio sample should contain a synthetic email"
    assert all(domain == "example.com" for domain in emails), emails
