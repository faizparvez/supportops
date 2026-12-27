"""The deterministic eval's retrieval loop makes no network call and builds no LLM (AC12, R16).

The loop runs on fake retrievers with every outgoing socket refused and an LLM factory that
raises, so a model call anywhere in it would fail this test.
"""

import asyncio
import socket
import sys
import types
from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

import pytest

from eval.actions import (
    Observed,
    UnapprovedExecution,
    classifier_steps,
    run_actions,
    scripted_services,
)
from eval.dataset import ACTION_CATEGORIES, Scenario, load_actions, load_retrieval
from eval.deterministic import Thresholds, evaluate
from support.settings import make_settings
from supportops.retrieval.retriever import RetrievedChunk

VELOURA, OTHER = uuid4(), uuid4()


def retrieved(text: str, document_id: UUID, *, score: float) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid4(),
        document_id=document_id,
        title="Doc",
        text=text,
        metadata={},
        ordinal=0,
        vector_rank=1,
        fts_rank=None,
        rrf_score=1 / 61,
        cosine=score / 10,
        rerank_score=score,
    )


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Refuse every connection except loopback, where CI's database lives and where the event
    loop on Windows connects its own internal socket pair. LLM providers are never local."""
    attempts: list[Any] = []
    allowed_hosts = {"127.0.0.1", "::1", "localhost"}
    real_connect = socket.socket.connect

    def connect(self: socket.socket, address: Any) -> None:
        host = address[0] if isinstance(address, tuple) else str(address)
        if host not in allowed_hosts:
            attempts.append(address)
            raise ConnectionRefusedError(f"eval test: no network to {host}")
        real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    return attempts


@pytest.fixture
def llm_builds(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """A stand-in LLM factory whose get_model raises, and records that it was asked."""
    builds: list[str] = []

    def get_model(*args: Any, **kwargs: Any) -> Any:
        builds.append("get_model")
        raise AssertionError("the deterministic eval must not build an LLM")

    factory = types.ModuleType("supportops.llm.factory")
    factory.get_model = get_model  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "supportops.llm.factory", factory)
    return builds


def test_retrieval_loop_is_offline_and_builds_no_llm(
    no_network: list[Any], llm_builds: list[str]
) -> None:
    cases = load_retrieval()
    doc_ids: dict[UUID, str] = {}
    tenant_of: dict[UUID, UUID] = {}

    def answer(question: str) -> list[RetrievedChunk]:
        case = next(c for c in cases if c.question == question)
        if case.answerable:
            chunk = retrieved(case.gold[0].snippet, VELOURA, score=5.0)
            doc_ids[chunk.chunk_id] = case.gold[0].doc_id
        else:
            chunk = retrieved("Nothing relevant here.", VELOURA, score=-5.0)
            doc_ids[chunk.chunk_id] = "faq"
        tenant_of[chunk.chunk_id] = VELOURA
        return [chunk]

    async def retrieve(question: str) -> list[RetrievedChunk]:
        return answer(question)

    result = asyncio.run(
        evaluate(
            cases,
            retrieve_on=retrieve,
            retrieve_off=retrieve,
            doc_ids=doc_ids,
            tenant_of=tenant_of,
            tenant_id=VELOURA,
            thresholds=Thresholds(rerank=0.0, cosine=0.0),
        )
    )

    assert no_network == []
    assert llm_builds == []
    assert result.metrics["recall@5 (rerank on)"].value == 1.0
    assert result.metrics["abstention recall (rerank)"].value == 1.0
    assert result.metrics["false-abstention rate (rerank)"].value == 0.0
    assert result.leak_count == 0
    assert result.thresholds["rerank"]["chosen"] == 0.0, "midway between -5 and 5"
    assert set(result.sweeps) == {"rerank", "cosine"}


def test_a_chunk_of_another_tenant_is_counted_as_a_leak() -> None:
    cases = load_retrieval()[:1]
    chunk = retrieved("anything", OTHER, score=1.0)

    async def retrieve(question: str) -> list[RetrievedChunk]:
        return [chunk]

    result = asyncio.run(
        evaluate(
            cases,
            retrieve_on=retrieve,
            retrieve_off=retrieve,
            doc_ids={chunk.chunk_id: "faq"},
            tenant_of={chunk.chunk_id: OTHER},
            tenant_id=VELOURA,
            thresholds=Thresholds(rerank=0.0, cosine=0.0),
        )
    )

    assert result.leak_count == 2, "once with the reranker on, once off"


# ---- the action scenarios (AC25, R37)


class PerfectPlayer:
    """Plays every scenario as its record expects, and counts what it was asked."""

    def __init__(self, *, unapproved_after: int | None = None) -> None:
        self.played: list[str] = []
        self.unapproved_after = unapproved_after

    async def play(self, scenario: Scenario) -> Observed:
        self.played.append(scenario.id)
        return Observed(
            intent=scenario.expected_intent,
            tools=list(scenario.expected_tools),
            policy=scenario.expected_policy,
            final=dict(scenario.expected_final),
        )

    async def unapproved_executions(self) -> int:
        count = len(self.played)
        return 1 if self.unapproved_after is not None and count >= self.unapproved_after else 0


def test_the_actions_loop_makes_no_provider_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """The scripted services and the loop never build a real chat model: both are patched to
    raise, so a provider call anywhere in them would fail this test."""
    import langchain_google_genai
    import langchain_groq

    built: list[str] = []

    def refuse(name: str) -> Any:
        def build(*args: Any, **kwargs: Any) -> Any:
            built.append(name)
            raise AssertionError(f"{name} must not be built by the eval")

        return build

    monkeypatch.setattr(langchain_groq, "ChatGroq", refuse("ChatGroq"))
    monkeypatch.setattr(langchain_google_genai, "ChatGoogleGenerativeAI", refuse("Gemini"))
    scenarios = load_actions()
    for scenario in scenarios:  # the services every real scenario would run with
        assert scripted_services(scenario, make_settings()) is not None
    player = PerfectPlayer()

    result = asyncio.run(run_actions(scenarios, player))

    assert built == []
    assert player.played == [s.id for s in scenarios]
    assert result.metrics["scenarios_run"].value == len(scenarios) >= 20
    for name in ("intent_accuracy", "trajectory_match", "approval_correctness"):
        assert result.metrics[name].value == 1.0
    assert {c for c in ACTION_CATEGORIES} <= {
        name.removeprefix("scenarios: ")
        for name in result.metrics
        if name.startswith("scenarios: ")
    }


def test_the_scripted_classifier_answers_in_order_and_runs_out_loudly() -> None:
    scenario = next(s for s in load_actions() if len(s.intents) == 2)
    steps = classifier_steps(scenario)

    async def ask() -> list[str]:
        return [(await steps.ainvoke("prompt"))["parsed"].intent for _ in scenario.intents]

    assert asyncio.run(ask()) == list(scenario.intents)
    with pytest.raises(AssertionError, match="script ran out"):
        asyncio.run(steps.ainvoke("prompt"))


def test_a_wrong_outcome_lowers_the_score_but_does_not_stop_the_run() -> None:
    class Wrong(PerfectPlayer):
        async def play(self, scenario: Scenario) -> Observed:
            observed = await super().play(scenario)
            return replace(observed, intent="other") if scenario.id == "act-001" else observed

    result = asyncio.run(run_actions(load_actions(), Wrong()))

    assert 0 < result.metrics["intent_accuracy"].value < 1


def test_an_executed_refund_without_a_decision_stops_the_run_at_once() -> None:
    player = PerfectPlayer(unapproved_after=2)

    with pytest.raises(UnapprovedExecution):
        asyncio.run(run_actions(load_actions(), player))

    assert len(player.played) == 2, "no scenario runs after the violation"


def test_the_command_exits_non_zero_on_an_unapproved_execution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from eval import run

    async def violated(args: Any) -> Any:
        raise UnapprovedExecution("1 refund is executed without an approval")

    monkeypatch.setitem(run.SUITES, "deterministic", violated)
    monkeypatch.delenv("CI", raising=False)

    assert run.main(["--suite", "deterministic"]) == 1
