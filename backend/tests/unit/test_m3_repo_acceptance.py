"""Acceptance tests for spec 04 (M3): committed eval results, CI wiring, lock file and docs.

Plain-text checks only, so they run without a database. They turn checks that /validate made by
hand into ones that run on every push.

AC14 (R16, R18): test_the_latest_deterministic_result_reports_every_metric_with_n,
                 test_eval_readme_history_links_committed_m3_results,
                 test_ci_runs_the_deterministic_eval_after_the_tests_with_a_summary,
                 test_ci_model_cache_comment_names_both_models
AC28 (R17, R52): test_an_llm_result_file_reports_the_r17_metrics_with_n,
                 test_adr_0007_records_measured_tokens_and_turns_per_day
AC39 (R51):      test_uv_lock_has_sse_starlette_and_no_langfuse
AC40 (R52):      test_changed_adrs_have_an_m3_revised_line, test_roadmap_puts_langfuse_under_m7,
                 test_roadmap_m3_states_what_happens_to_the_spike

"Committed" means tracked by git, not merely present on disk: `*-llm.json` results are
gitignored, and a local run can leave untracked files that CI's checkout never has.
"""

import json
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
RESULTS = REPO_ROOT / "docs" / "eval" / "results"
EMBEDDER = "BAAI/bge-small-en-v1.5"
RERANKER = "Xenova/ms-marco-MiniLM-L-6-v2"


def read(relative: str) -> str:
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


def load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def committed_results() -> list[Path]:
    """The result files git tracks, so ignored or untracked local runs never count."""
    done = subprocess.run(
        ["git", "ls-files", "--", "docs/eval/results/*.json"],  # noqa: S607 - fixed arguments
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return sorted(REPO_ROOT / line for line in done.stdout.splitlines() if line)


def deterministic_results() -> list[Path]:
    return [p for p in committed_results() if load(p).get("suite") == "deterministic"]


# ---------- Committed eval results (AC14, AC28) ----------


# AC14 (R16: every number printed with n; reranker on and off with the lift; abstention per
# scorer; the leak count is 0)
def test_the_latest_deterministic_result_reports_every_metric_with_n() -> None:
    results = deterministic_results()
    assert results, "no committed result with suite: deterministic in docs/eval/results/"
    data = load(results[-1])

    metrics = data["metrics"]
    for name in (
        "recall@5 (rerank on)",
        "recall@5 (rerank off)",
        "recall@5 lift",
        "mrr (rerank on)",
        "mrr (rerank off)",
        "mrr lift",
        "abstention recall (rerank)",
        "abstention precision (rerank)",
        "false-abstention rate (rerank)",
        "abstention recall (cosine)",
        "abstention precision (cosine)",
        "false-abstention rate (cosine)",
        "leak_count",
    ):
        assert name in metrics, f"missing metric {name!r}"
    for name, metric in metrics.items():
        assert isinstance(metric["n"], int) and metric["n"] > 0, f"{name} has no n"
    assert metrics["leak_count"]["value"] == 0
    assert data["models"] == {"embedder": EMBEDDER, "reranker": RERANKER}
    assert set(data["sweeps"]) >= {"rerank", "cosine"}, "a sweep table for each score"
    assert all(data["sweeps"][scorer] for scorer in ("rerank", "cosine"))


# AC14 (docs/eval/README.md gets the M3 row of its history table)
def test_eval_readme_history_links_committed_m3_results() -> None:
    rows = [line for line in read("docs/eval/README.md").splitlines() if line.startswith("| M3")]
    committed = committed_results()

    assert rows, "no M3 row in the history table"
    for row in rows:
        links = re.findall(r"\(results/([^)]+\.json)\)", row)
        assert links, f"row links no result file: {row}"
        for name in links:
            assert RESULTS / name in committed, f"{name} is linked but not committed"
            assert load(RESULTS / name)["suite"] == "deterministic"


# AC28 (R17: what --suite llm reports). LLM results are local and gitignored, so this builds
# one from synthetic turns with the suite's own metrics and the real result writer.
def test_an_llm_result_file_reports_the_r17_metrics_with_n(tmp_path: Path) -> None:
    from eval.llm_suite import _metrics
    from eval.results import EvalResult, write_result
    from supportops.chat.handler import TurnResult

    answerable = SimpleNamespace(id="ret-001", answerable=True)
    unanswerable = SimpleNamespace(id="una-001", answerable=False)
    rows = [
        (answerable, TurnResult(abstained=False, llm_call_id=uuid4()), None),
        # The citation check failing counts as abstaining (R17).
        (answerable, TurnResult(True, "citation_check", llm_call_id=uuid4()), None),
        (unanswerable, TurnResult(abstained=True, reason="low_score"), None),
    ]
    calls = [
        SimpleNamespace(status="ok", fallback_used=False, prompt_tokens=900, completion_tokens=100),
        SimpleNamespace(status="ok", fallback_used=True, prompt_tokens=1100, completion_tokens=100),
    ]
    result = EvalResult(suite="llm", metrics=_metrics(rows, calls))  # type: ignore[arg-type]

    path = write_result(result, tmp_path)

    assert path.name.endswith("-llm.json"), "never overwrites the committed deterministic file"
    data = load(path)
    assert data["suite"] == "llm"
    metrics = data["metrics"]
    expected = {  # name: (value, n)
        "abstention recall": (1.0, 1),
        "abstention precision": (0.5, 2),
        "false abstention rate": (0.5, 2),
        "citation validity": (0.5, 2),
        "citation-check failure share": (0.5, 2),
        "fallback use": (0.5, 2),
        "mean tokens per call": (1100.0, 2),
    }
    for name, (value, n) in expected.items():
        assert name in metrics, f"missing metric {name!r}"
        assert metrics[name]["n"] == n, f"{name}: n"
        assert metrics[name]["value"] == pytest.approx(value), f"{name}: value"


def m3_revised_lines(number: str) -> list[str]:
    (path,) = (REPO_ROOT / "docs" / "adr").glob(f"{number}-*.md")
    return [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if re.match(r"- \*\*Revised:\*\* \d{4}-\d{2}-\d{2} \(M3", line)
    ]


# AC28 (R52: the three-model chain, and the measured tokens per call and turns per day)
def test_adr_0007_records_measured_tokens_and_turns_per_day() -> None:
    lines = m3_revised_lines("0007")
    assert lines, "ADR-0007 has no M3 Revised line"
    text = " ".join(lines)

    for model in ("openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"):
        assert model in text
    assert re.search(r"[\d.,]+\s*tokens per answer call", text), "no measured tokens per call"
    assert re.search(r"\d+ answered turns per", text), "no turns-per-day figure"


# ---------- CI (AC14, R18) ----------


def ci_backend_steps() -> list[str]:
    """The step names of ci.yml, in order."""
    return re.findall(r"^\s+- name: (.+)$", read(".github/workflows/ci.yml"), re.MULTILINE)


# AC14 (R18: after the tests, with the cached models, into the job summary; report-only)
def test_ci_runs_the_deterministic_eval_after_the_tests_with_a_summary() -> None:
    workflow = read(".github/workflows/ci.yml")
    steps = ci_backend_steps()
    evals = [s for s in steps if s.startswith("Eval (deterministic")]

    assert len(evals) == 1
    assert steps.index(evals[0]) > steps.index("Tests (unit + integration)")
    assert steps.index(evals[0]) > steps.index("Cache models")
    step = workflow[workflow.index(f"- name: {evals[0]}") :]
    step = step[: step.index("\n      - name:")]
    command = r"eval\.run --suite deterministic\b.*--summary \"\$GITHUB_STEP_SUMMARY\""
    assert re.search(command, step)
    assert "continue-on-error" not in step, "a crash or a leak must fail the job"
    assert "--suite llm" not in workflow, "CI never calls an LLM"


# AC14 (R18: the stale comment above "Cache models" names both models)
def test_ci_model_cache_comment_names_both_models() -> None:
    workflow = read(".github/workflows/ci.yml")
    before = workflow[: workflow.index("- name: Cache models")]
    comment = "\n".join(
        line.strip() for line in before.splitlines()[-4:] if line.strip().startswith("#")
    )

    assert "bge-small" in comment
    assert "MiniLM" in comment


# ---------- Dependencies (AC39, R51) ----------


# AC39
def test_uv_lock_has_sse_starlette_and_no_langfuse() -> None:
    lock = read("uv.lock")

    assert re.search(r'^name = "sse-starlette"$', lock, re.MULTILINE)
    assert re.search(r'^name = "langfuse"$', lock, re.MULTILINE) is None
    assert re.search(r'^name = "langchain"$', lock, re.MULTILINE) is None
    assert re.search(r'"sse-starlette[>=~]', read("pyproject.toml"))


# ---------- Docs (AC40, R52) ----------


# AC40
@pytest.mark.parametrize(
    ("number", "phrase"),
    [
        pytest.param("0007", "qwen/qwen3.8-27b", id="0007-three-model-chain"),
        pytest.param("0008", "init_chat_model", id="0008-no-init_chat_model"),
        pytest.param("0014", "`replace`", id="0014-replace-event"),
        pytest.param("0018", "rate_counters", id="0018-m3-scopes"),
        pytest.param("0019", "M7", id="0019-langfuse-in-m7"),
    ],
)
def test_changed_adrs_have_an_m3_revised_line(number: str, phrase: str) -> None:
    lines = m3_revised_lines(number)

    assert any(phrase in line for line in lines), f"ADR-{number}: {lines}"


def milestone(number: str) -> str:
    """One milestone's section of the roadmap."""
    text = read("docs/02-roadmap.md")
    start = text.index(f"## {number}: ")
    return text[start : text.index("\n## ", start)]


# AC40 (Langfuse is under M7, and M3 mentions it only to say it moved there)
def test_roadmap_puts_langfuse_under_m7() -> None:
    assert "Langfuse" in milestone("M7")
    m3_mentions = [line for line in milestone("M3").splitlines() if "Langfuse" in line]
    assert all("M7" in line for line in m3_mentions), m3_mentions


# AC40 (the spike module's fate is stated in M3's entry)
def test_roadmap_m3_states_what_happens_to_the_spike() -> None:
    lines = [line for line in milestone("M3").splitlines() if "spike" in line.lower()]

    assert any("M9" in line for line in lines), lines
