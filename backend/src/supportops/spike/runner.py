"""Run the spike steps once, in order, with timing, error capture and memory samples (R6-R8, R11).

Steps are called through the `steps` module (not imported by name), so tests can replace any
of them with a fake via `monkeypatch.setattr(steps, ...)`.
"""

import asyncio
import inspect
import logging
import time
from collections.abc import Callable
from typing import Any

from supportops.config import Settings
from supportops.db.engine import to_libpq_url
from supportops.spike import memory, steps
from supportops.spike.report import SpikeReport, StepResult

logger = logging.getLogger(__name__)

# Pause before the "steady" sample, so short-lived allocations from the workload can be freed.
SETTLE_SECONDS = 2.0

SKIPPED = StepResult(status="skipped", duration_ms=None, error=None)


class InitFailed(Exception):
    """A workload step's object failed to build; this class name is what the report shows."""


async def run_step(name: str, fn: Callable[[], Any]) -> tuple[StepResult, Any]:
    """Time one step (sync or async); on error, log it in full but report the class name only.

    Results are `Any` because every step returns an object from an untyped library boundary.
    """
    started = time.perf_counter()
    try:
        result = fn()
        if inspect.isawaitable(result):
            result = await result
    except Exception as exc:
        # The full message and traceback stay in the server log; the report gets the class name
        # only, because a message can carry a DSN or a key (R11).
        logger.exception("Spike step %s failed", name)
        _log_memory(name, "error")
        return StepResult(
            status="error", duration_ms=_ms_since(started), error=type(exc).__name__
        ), None
    _log_memory(name, "ok")
    return StepResult(status="ok", duration_ms=_ms_since(started), error=None), result


def _log_memory(name: str, status: str) -> None:
    """Log RSS after a step, so an OOM kill (no report, no /health) still shows the last step
    reached in the container log."""
    logger.info(
        "Spike step %s %s: rss=%s MiB peak=%s MiB",
        name,
        status,
        memory.rss_mib(),
        memory.peak_rss_mib(),
    )


def _ensure_log_output() -> None:
    """Make the per-step INFO lines visible under uvicorn.

    uvicorn configures only its own loggers, so app loggers fall through to Python's last-resort
    handler, which shows WARNING and above only. Scoped to this module's logger, and adds no
    handler if one is already configured (pytest's caplog, or a later app-wide logging setup).
    """
    if logger.level == logging.NOTSET:
        logger.setLevel(logging.INFO)
    if not logger.handlers and not logging.getLogger().handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
        logger.addHandler(handler)


def _ms_since(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


def _built(init: StepResult, obj: Any, name: str) -> Any:
    """Return an object built by an init step, or raise InitFailed if that step didn't succeed."""
    if init.status != "ok":
        raise InitFailed(name)
    return obj


async def run_spike(settings: Settings, started_at: float) -> SpikeReport:
    """Build the real dependency set once, run each operation once, snapshot memory (R6-R8)."""
    _ensure_log_output()
    models_dir, threads = settings.models_dir, settings.onnx_threads
    init: dict[str, StepResult] = {}
    workload: dict[str, StepResult] = {}

    # 1. Imports alone, so their memory cost is visible separately from the models.
    init["imports"], _ = await run_step("imports", steps.import_libraries)
    rss_after_imports = memory.rss_mib()

    # 2. Build every object the product will hold in memory.
    init["graph"], _ = await run_step("graph", steps.build_graph)
    init["presidio"], analyzer = await run_step("presidio", steps.build_analyzer)
    init["embedder"], embedder = await run_step(
        "embedder", lambda: steps.build_embedder(models_dir, threads)
    )
    reranker: Any = None
    if settings.reranker_enabled:
        init["reranker"], reranker = await run_step(
            "reranker", lambda: steps.build_reranker(models_dir, threads)
        )
    else:
        init["reranker"] = SKIPPED
    init["llm_clients"], _ = await run_step("llm_clients", steps.build_llm_clients)
    rss_after_models = memory.rss_mib()

    # 3. Run each operation once, so lazily allocated buffers show up in the numbers.
    workload["embed"], _ = await run_step(
        "embed", lambda: steps.embed_once(_built(init["embedder"], embedder, "embedder"))
    )
    if settings.reranker_enabled:
        workload["rerank"], _ = await run_step(
            "rerank", lambda: steps.rerank_once(_built(init["reranker"], reranker, "reranker"))
        )
    else:
        workload["rerank"] = SKIPPED
    workload["presidio_analyze"], _ = await run_step(
        "presidio_analyze",
        lambda: steps.analyze_once(_built(init["presidio"], analyzer, "presidio")),
    )
    database_url = settings.app_database_url
    if database_url is None:
        workload["db"] = SKIPPED
    else:
        # The URL is converted inside the step: a malformed URL must be reported as the
        # db step's error (R11), not raised out of the lifespan, where it would stop the app.
        workload["db"], _ = await run_step(
            "db", lambda: steps.db_round_trip(to_libpq_url(database_url.get_secret_value()))
        )

    # 4. Startup cost as a cold start would pay it (the settle delay below is excluded).
    app_init_seconds = round(time.perf_counter() - started_at, 2)

    # 5. Let the workload's temporary allocations go, then take the steady and peak samples.
    await asyncio.sleep(SETTLE_SECONDS)
    return SpikeReport(
        reranker_enabled=settings.reranker_enabled,
        onnx_threads=threads,
        git_sha=settings.git_sha,
        app_init_seconds=app_init_seconds,
        settle_seconds=SETTLE_SECONDS,
        rss_after_imports_mib=rss_after_imports,
        rss_after_models_mib=rss_after_models,
        rss_steady_mib=memory.rss_mib(),
        rss_peak_mib=memory.peak_rss_mib(),
        cgroup_current_mib=memory.cgroup_mib("memory.current"),
        cgroup_peak_mib=memory.cgroup_mib("memory.peak"),
        cgroup_limit_mib=memory.cgroup_mib("memory.max"),
        init=init,
        steps=workload,
    )
