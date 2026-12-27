"""Eval results: the JSON file in docs/eval/results/ and the Markdown table (eval plan §5, R18)."""

import json
import os
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eval.dataset import ACTIONS_VERSION, DATASET_VERSION

DEFAULT_OUTPUT_DIR = Path("docs/eval/results")


@dataclass(frozen=True)
class Metric:
    """A number and how many questions it was measured on: small n means a noisy number."""

    value: float
    n: int


@dataclass
class EvalResult:
    """Everything one run measured. `sweeps` maps a scorer to its rows of threshold rates."""

    suite: str
    metrics: dict[str, Metric]
    models: dict[str, str] = field(default_factory=dict)
    thresholds: dict[str, dict[str, Any]] = field(default_factory=dict)
    sweeps: dict[str, list[dict[str, float]]] = field(default_factory=dict)
    rerank_latency_ms: dict[str, float] | None = None
    # Lines for a person: for example the action scenarios that did not come out as expected.
    notes: list[str] = field(default_factory=list)

    @property
    def leak_count(self) -> int:
        leaks = self.metrics.get("leak_count")
        return int(leaks.value) if leaks else 0


def git_sha() -> str:
    """The commit measured: CI's GITHUB_SHA, else the local HEAD, else "unknown"."""
    sha = os.environ.get("GITHUB_SHA")
    if sha:
        return sha
    try:
        done = subprocess.run(
            ["git", "rev-parse", "HEAD"],  # noqa: S607 - git from PATH, fixed arguments
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return done.stdout.strip()


def result_filename(date: str, sha: str, *, suite: str = "deterministic") -> str:
    """<YYYY-MM-DD>-<short sha>.json: sorts by date, and names the commit.

    Other suites add their name, so a local LLM run never overwrites the committed baseline.
    """
    suffix = "" if suite == "deterministic" else f"-{suite}"
    return f"{date}-{sha[:7]}{suffix}.json"


def to_json(result: EvalResult, *, date: str, sha: str) -> dict[str, Any]:
    """The result file's content (eval plan §5 plus R16's and R33's fields)."""
    return {
        "git_sha": sha,
        "date": date,
        "suite": result.suite,
        "dataset_version": DATASET_VERSION,
        "actions_version": ACTIONS_VERSION if "scenarios_run" in result.metrics else None,
        "models": result.models,
        "metrics": {name: {"value": m.value, "n": m.n} for name, m in result.metrics.items()},
        "thresholds": result.thresholds,
        "sweeps": result.sweeps,
        "rerank_latency_ms": result.rerank_latency_ms,
    }


def write_result(result: EvalResult, output_dir: Path) -> Path:
    """Write the JSON file and return its path."""
    date, sha = datetime.now(UTC).date().isoformat(), git_sha()
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / result_filename(date, sha, suite=result.suite)
    data = to_json(result, date=date, sha=sha)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.3f}"


def markdown_table(result: EvalResult) -> str:
    """Metrics with n next to every number, then one table per threshold sweep."""
    lines = [
        f"### Eval: {result.suite}",
        "",
        "| Metric | Value | n |",
        "| --- | --- | --- |",
        *(f"| {name} | {_number(m.value)} | {m.n} |" for name, m in result.metrics.items()),
    ]
    if result.rerank_latency_ms:
        latency = result.rerank_latency_ms
        lines.append(
            f"| rerank latency p50 / p95 (ms) | {_number(latency['p50'])} / "
            f"{_number(latency['p95'])} | {int(latency['n'])} |"
        )
    for scorer, rows in result.sweeps.items():
        lines += [
            "",
            f"#### Threshold sweep: {scorer}",
            "",
            "| Threshold | Abstention recall | False-abstention rate | n (answerable / not) |",
            "| --- | --- | --- | --- |",
            *(
                f"| {row['threshold']:.4f} | {_number(row['recall'])} | "
                f"{_number(row['false_rate'])} | {int(row['n_answerable'])} / "
                f"{int(row['n_unanswerable'])} |"
                for row in rows
            ),
        ]
    for scorer, threshold in result.thresholds.items():
        lines.append(
            f"\nThreshold `{scorer}`: configured {threshold['configured']}, "
            f"chosen {threshold['chosen']}"
        )
    lines.extend(f"\n{note}" for note in result.notes)
    return "\n".join(lines) + "\n"


def append_summary(path: Path, result: EvalResult) -> None:
    """Append the table to a file such as $GITHUB_STEP_SUMMARY."""
    with path.open("a", encoding="utf-8") as out:
        out.write("\n" + markdown_table(result))
