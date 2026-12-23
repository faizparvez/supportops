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


# ---------- The LLM suite's refusals and chain (spec 04, R17; Q2 decided) ----------

QWEN, GPT_OSS_20B, GEMINI = "qwen/qwen3.8-27b", "openai/gpt-oss-20b", "gemini-3.5-flash-lite"


def keyed_settings() -> Any:
    from pydantic import SecretStr

    from support.settings import make_settings

    return make_settings(
        groq_api_key=SecretStr("test-groq"), google_api_key=SecretStr("test-google")
    )


@pytest.mark.parametrize("model", ["no-such-model", "openai/gpt-oss-120b"])
def test_llm_suite_refuses_an_unknown_model_or_the_primary(
    model: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("CI", raising=False)

    assert run.main(["--suite", "llm", "--model", model]) == 2
    assert "--model" in capsys.readouterr().err


def test_llm_suite_default_chain_is_qwen_then_gpt_oss_20b_without_gemini() -> None:
    from eval.llm_suite import select_slots
    from supportops.llm.factory import build_answer_models

    slots = select_slots(build_answer_models(keyed_settings()), keyed_settings(), None)

    assert [pool.model for pool, _ in slots] == [QWEN, GPT_OSS_20B]


def test_llm_suite_can_start_at_gpt_oss_20b() -> None:
    from eval.llm_suite import select_slots
    from supportops.llm.factory import build_answer_models

    slots = select_slots(build_answer_models(keyed_settings()), keyed_settings(), GPT_OSS_20B)

    assert [pool.model for pool, _ in slots] == [GPT_OSS_20B]


def test_llm_suite_gemini_runs_alone() -> None:
    from eval.llm_suite import select_slots
    from supportops.llm.factory import build_answer_models

    slots = select_slots(build_answer_models(keyed_settings()), keyed_settings(), GEMINI)

    assert [pool.model for pool, _ in slots] == [GEMINI]


def test_llm_suite_refuses_without_indexed_veloura_chunks(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from eval import llm_suite

    async def no_chunks(engine: object) -> int:
        return 0

    built: list[object] = []

    class FakeEngine:
        async def dispose(self) -> None:
            return None

    def fake_engine(url: str) -> FakeEngine:
        built.append(url)
        return FakeEngine()

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    monkeypatch.setenv("APP_DATABASE_URL", "postgresql+psycopg://u:p@localhost:5432/never")
    monkeypatch.setattr(llm_suite, "count_indexed_chunks", no_chunks)
    monkeypatch.setattr(llm_suite, "build_engine", fake_engine)

    assert run.main(["--suite", "llm", "--output-dir", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert "run the seeder" in err and "supportops.jobs --drain" in err
    assert len(built) == 1
    assert list(tmp_path.iterdir()) == []


def test_llm_results_never_overwrite_the_deterministic_file() -> None:
    assert result_filename("2026-12-21", "0123456789abcdef", suite="llm") == (
        "2026-12-21-0123456-llm.json"
    )


# ---------- --allow-primary and --repeat (spec 04, R17 revised 2026-12-24) ----------

PRIMARY = "openai/gpt-oss-120b"


@pytest.fixture
def offline_llm(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The real `_llm` and `run_llm` up to the database: engine, chunk count, pool usage and the
    case loop are fakes, so the refusals, the warning and the arguments are what's tested."""
    from eval import llm_suite
    from supportops.llm import budget

    seen: dict[str, Any] = {}

    class FakeEngine:
        async def dispose(self) -> None:
            return None

    async def chunks(engine: object) -> int:
        return 10

    async def usage(engine: object, pool: Any, *, now: object) -> tuple[int, int]:
        seen["usage_pool"] = pool.key
        return (17, 3497)

    async def cases(engine: object, settings: object, slots: Any, picked: Any, *, repeat: int):  # type: ignore[no-untyped-def]
        seen["chain"] = [pool.model for pool, _ in slots]
        seen["repeat"] = repeat
        return canned()

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq")
    monkeypatch.setenv("APP_DATABASE_URL", "postgresql+psycopg://u:p@localhost:5432/never")
    monkeypatch.setattr(llm_suite, "build_engine", lambda url: FakeEngine())
    monkeypatch.setattr(llm_suite, "count_indexed_chunks", chunks)
    monkeypatch.setattr(budget, "pool_usage", usage)
    monkeypatch.setattr(llm_suite, "_run_cases", cases)
    return seen


def test_allow_primary_lets_model_name_the_primary_and_warns_with_its_usage(
    offline_llm: dict[str, Any], capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    code = run.main(
        ["--suite", "llm", "--model", PRIMARY, "--allow-primary", "--output-dir", str(tmp_path)]
    )

    err = capsys.readouterr().err
    assert code == 0
    assert offline_llm["chain"] == [PRIMARY, QWEN, GPT_OSS_20B]
    assert offline_llm["usage_pool"] == f"groq:{PRIMARY}"
    assert "WARNING: --allow-primary" in err
    assert f"groq:{PRIMARY}" in err and "17 of 80 requests" in err


def test_allow_primary_alone_keeps_the_default_chain_and_does_not_warn(
    offline_llm: dict[str, Any], capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    assert run.main(["--suite", "llm", "--allow-primary", "--output-dir", str(tmp_path)]) == 0

    assert offline_llm["chain"] == [QWEN, GPT_OSS_20B]
    assert "WARNING" not in capsys.readouterr().err


def test_allow_primary_still_refuses_in_ci(
    offline_llm: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("CI", "true")

    assert run.main(["--suite", "llm", "--model", PRIMARY, "--allow-primary"]) == 2
    assert "chain" not in offline_llm
    assert "CI" in capsys.readouterr().err


def test_repeat_reaches_the_case_loop(offline_llm: dict[str, Any], tmp_path: Path) -> None:
    assert run.main(["--suite", "llm", "--repeat", "5", "--output-dir", str(tmp_path)]) == 0

    assert offline_llm["repeat"] == 5


@pytest.mark.parametrize("repeat", ["0", "-1"])
def test_repeat_below_one_is_refused(
    repeat: str, offline_llm: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run.main(["--suite", "llm", "--repeat", repeat]) == 2
    assert "--repeat" in capsys.readouterr().err
    assert "chain" not in offline_llm


def test_repeated_runs_report_the_citation_check_failure_share_per_question() -> None:
    from types import SimpleNamespace
    from uuid import uuid4

    from eval.llm_suite import _metrics
    from supportops.chat.handler import TurnResult

    def answered() -> TurnResult:
        return TurnResult(abstained=False, llm_call_id=uuid4())

    def rejected() -> TurnResult:
        return TurnResult(abstained=True, reason="citation_check", llm_call_id=uuid4())

    ret1 = SimpleNamespace(id="ret-001", answerable=True)
    ret3 = SimpleNamespace(id="ret-003", answerable=True)
    rows = [
        *[(ret1, r, None) for r in (answered(), rejected(), answered(), answered(), rejected())],
        *[(ret3, rejected(), None) for _ in range(5)],
    ]

    metrics = _metrics(rows, [], per_question=True)  # type: ignore[arg-type]

    assert metrics["citation-check failure share: ret-001"].value == pytest.approx(0.4)
    assert metrics["citation-check failure share: ret-001"].n == 5
    assert metrics["citation-check failure share: ret-003"].value == 1.0
    assert metrics["citation-check failure share"].value == pytest.approx(0.7)
    assert metrics["citation-check failure share"].n == 10


def test_a_single_run_has_no_per_question_rows() -> None:
    from eval.llm_suite import _metrics

    assert not any(":" in name for name in _metrics([], []))
