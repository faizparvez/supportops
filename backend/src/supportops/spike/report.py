"""Pydantic models for the cached spike report served by `GET /spike` (no heavy imports)."""

from typing import Literal

from pydantic import BaseModel

StepStatus = Literal["ok", "error", "skipped"]


class StepResult(BaseModel):
    """Outcome of one init or workload step; `error` holds the exception class name only (R11)."""

    status: StepStatus
    duration_ms: float | None  # None when skipped
    error: str | None  # exception class name only, never the message


class SpikeReport(BaseModel):
    """One startup measurement of the real dependency set (R6-R8).

    The memory fields sit at the top level so `measure_rss.sh` can read them with grep,
    without jq or Python.
    """

    reranker_enabled: bool
    onnx_threads: int
    git_sha: str | None
    app_init_seconds: float  # lifespan start -> workload done (settle delay excluded)
    settle_seconds: float  # fixed delay before the steady sample
    rss_after_imports_mib: float | None
    rss_after_models_mib: float | None
    rss_steady_mib: float | None
    rss_peak_mib: float | None  # VmHWM, the process high-water mark
    cgroup_current_mib: float | None
    cgroup_peak_mib: float | None
    cgroup_limit_mib: float | None  # memory.max; None if "max" or missing
    init: dict[str, StepResult]  # imports, graph, presidio, embedder, reranker, llm_clients
    steps: dict[str, StepResult]  # embed, rerank, presidio_analyze, db
