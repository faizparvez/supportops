"""The eval command line: refusals, exit codes and the job-summary table (AC12, AC13, R16-R18)."""

import json
from pathlib import Path
from typing import Any

import pytest

from eval import run
from eval.results import EvalResult, Metric, markdown_table, result_filename


def canned(leaks: int = 0) -> EvalResult:
    return EvalResult(
        suite="deterministic",
        metrics={
            "recall@5 (rerank on)": Metric(0.875, 24),
            "mrr (rerank on)": Metric(0.7123, 24),
            "leak_count": Metric(leaks, 48),
        },
        models={"embedder": "BAAI/bge-small-en-v1.5", "reranker": "Xenova/ms-marco-MiniLM-L-6-v2"},
    )


@pytest.fixture
def suites(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[Any]]:
    """Replace both suites with spies, so no test here touches a database or a model."""
    calls: dict[str, list[Any]] = {"deterministic": [], "llm": []}

    def spy(name: str, result: EvalResult) -> Any:
        async def suite(args: Any) -> EvalResult:
            calls[name].append(args)
            return result

        return suite

    monkeypatch.setitem(run.SUITES, "deterministic", spy("deterministic", canned()))
    monkeypatch.setitem(run.SUITES, "llm", spy("llm", canned()))
    monkeypatch.delenv("CI", raising=False)
    return calls


# AC13 (R17: CI never calls an LLM)
def test_llm_suite_refuses_in_ci(
    suites: dict[str, list[Any]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("CI", "true")

    assert run.main(["--suite", "llm"]) == 2
    assert suites["llm"] == []
    assert "CI" in capsys.readouterr().err


# R16 (the deterministic suite resets a database, so only the test one)
def test_deterministic_suite_refuses_without_the_test_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TEST_DATABASE_URL", "")
    monkeypatch.setenv("TEST_APP_DATABASE_URL", "")

    assert run.main(["--suite", "deterministic"]) == 2
    assert "TEST_DATABASE_URL" in capsys.readouterr().err


def test_a_successful_run_writes_the_result_and_returns_0(
    suites: dict[str, list[Any]], tmp_path: Path
) -> None:
    assert run.main(["--suite", "deterministic", "--output-dir", str(tmp_path)]) == 0

    (written,) = tmp_path.glob("*.json")
    data = json.loads(written.read_text(encoding="utf-8"))
    assert data["suite"] == "deterministic"
    assert data["dataset_version"] == "retrieval@v1"
    assert data["metrics"]["recall@5 (rerank on)"] == {"value": 0.875, "n": 24}
    assert data["models"]["embedder"] == "BAAI/bge-small-en-v1.5"
    assert data["git_sha"] and data["date"]
    assert written.name == result_filename(data["date"], data["git_sha"])


# R18 (CI passes $GITHUB_STEP_SUMMARY)
def test_summary_appends_a_markdown_table(suites: dict[str, list[Any]], tmp_path: Path) -> None:
    summary = tmp_path / "summary.md"
    summary.write_text("earlier step\n", encoding="utf-8")

    code = run.main(
        ["--suite", "deterministic", "--output-dir", str(tmp_path), "--summary", str(summary)]
    )

    text = summary.read_text(encoding="utf-8")
    assert code == 0
    assert text.startswith("earlier step\n")
    assert "| recall@5 (rerank on) | 0.875 | 24 |" in text


def test_a_leak_returns_1(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async def leaky(args: Any) -> EvalResult:
        return canned(leaks=1)

    monkeypatch.setitem(run.SUITES, "deterministic", leaky)

    assert run.main(["--suite", "deterministic", "--output-dir", str(tmp_path)]) == 1


def test_a_crash_returns_1(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async def crash(args: Any) -> EvalResult:
        raise RuntimeError("boom")

    monkeypatch.setitem(run.SUITES, "deterministic", crash)

    assert run.main(["--suite", "deterministic", "--output-dir", str(tmp_path)]) == 1


def test_markdown_table_puts_n_next_to_every_number() -> None:
    table = markdown_table(canned())

    assert "| Metric | Value | n |" in table
    assert "| mrr (rerank on) | 0.712 | 24 |" in table
    assert "| leak_count | 0 | 48 |" in table


def test_result_filename_is_date_and_short_sha() -> None:
    assert result_filename("2026-12-21", "0123456789abcdef") == "2026-12-21-0123456.json"
