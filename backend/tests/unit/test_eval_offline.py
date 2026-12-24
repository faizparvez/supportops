"""The deterministic eval's retrieval loop makes no network call and builds no LLM (AC12, R16).

The loop runs on fake retrievers with every outgoing socket refused and an LLM factory that
raises, so a model call anywhere in it would fail this test.
"""

import asyncio
import socket
import sys
import types
from typing import Any
from uuid import UUID, uuid4

import pytest

from eval.dataset import load_retrieval
from eval.deterministic import Thresholds, evaluate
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
