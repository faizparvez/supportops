"""The deterministic suite: retrieval quality, abstention and the action scenarios, with no real
LLM (spec 04, R16; spec 06, R37).

It resets the TEST database (downgrade base, upgrade head, seed), indexes the seed documents
with the real bge-small model, then asks every golden question as Veloura, with the reranker
on and off. Never run it while pytest is running: both use the test database.
"""

import asyncio
import os
import secrets
import statistics
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from alembic import command
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from eval.actions import run_scenarios_on_database
from eval.dataset import RetrievalCase, load_retrieval
from eval.metrics import (
    abstention_scores,
    first_hit_rank,
    mrr,
    pick_threshold,
    recall_at_k,
    sweep,
    threshold_gap,
)
from eval.results import EvalResult, Metric
from eval.run import Refused
from supportops.clock import utc_now
from supportops.config import Settings, get_settings
from supportops.db.engine import build_engine
from supportops.db.models import Chunk, Document
from supportops.db.session import tenant_session
from supportops.graph.runner import setup_checkpoints
from supportops.jobs.worker import Worker
from supportops.retrieval.embedder import INDEX_MODEL_ID
from supportops.retrieval.models import ModelCache
from supportops.retrieval.reranker import RERANK_MODEL_ID, Reranker
from supportops.retrieval.retriever import ChunkRetriever, RetrievedChunk
from supportops.seed.data import TENANTS, VELOURA
from supportops.seed.seeder import seed

K = 5
ALEMBIC_INI = Path(__file__).resolve().parents[1] / "backend" / "alembic.ini"
MODEL_DIRS = (
    "models--Qdrant--bge-small-en-v1.5-onnx-Q",
    "models--Xenova--ms-marco-MiniLM-L-6-v2",
)

Retrieve = Callable[[str], Awaitable[Sequence[RetrievedChunk]]]


@dataclass(frozen=True)
class Thresholds:
    """The configured abstain thresholds (R33), one per scorer."""

    rerank: float
    cosine: float


class TimedReranker:
    """Wraps the reranker to record how long each call takes (ADR-0010's latency figure)."""

    def __init__(self, inner: Reranker) -> None:
        self.inner = inner
        self.model_id = inner.model_id
        self.durations_ms: list[float] = []

    def rerank(self, query: str, texts: Sequence[str]) -> list[float]:
        started = time.perf_counter()
        scores = self.inner.rerank(query, texts)
        self.durations_ms.append((time.perf_counter() - started) * 1000)
        return scores


def _abstains(chunks: Sequence[RetrievedChunk], *, scorer: str, threshold: float) -> bool:
    """R33's rule only: no chunks, or the top chunk's score below the threshold."""
    score = _top_score(chunks, scorer)
    return score is None or score < threshold


def _top_score(chunks: Sequence[RetrievedChunk], scorer: str) -> float | None:
    if not chunks:
        return None
    return chunks[0].rerank_score if scorer == "rerank" else chunks[0].cosine


async def evaluate(
    cases: Sequence[RetrievalCase],
    *,
    retrieve_on: Retrieve,
    retrieve_off: Retrieve,
    doc_ids: Mapping[UUID, str],
    tenant_of: Mapping[UUID, UUID],
    tenant_id: UUID,
    thresholds: Thresholds,
) -> EvalResult:
    """Ask every question twice and compute the metrics. No database or model of its own:
    the two retrieve functions bring them, so this loop is unit-tested offline (AC12)."""
    on = {case.id: list(await retrieve_on(case.question)) for case in cases}
    off = {case.id: list(await retrieve_off(case.question)) for case in cases}

    answerable = [case for case in cases if case.answerable]
    ranks_on = [first_hit_rank(on[c.id][:K], c.gold, doc_ids) for c in answerable]
    ranks_off = [first_hit_rank(off[c.id][:K], c.gold, doc_ids) for c in answerable]
    n = len(answerable)

    retrieved = [chunk for runs in (on, off) for chunks in runs.values() for chunk in chunks]
    leaks = sum(1 for chunk in retrieved if tenant_of.get(chunk.chunk_id) != tenant_id)

    metrics = {
        "recall@5 (rerank on)": Metric(recall_at_k(ranks_on, K), n),
        "recall@5 (rerank off)": Metric(recall_at_k(ranks_off, K), n),
        "recall@5 lift": Metric(recall_at_k(ranks_on, K) - recall_at_k(ranks_off, K), n),
        "mrr (rerank on)": Metric(mrr(ranks_on), n),
        "mrr (rerank off)": Metric(mrr(ranks_off), n),
        "mrr lift": Metric(mrr(ranks_on) - mrr(ranks_off), n),
    }
    sweeps: dict[str, list[dict[str, float]]] = {}
    chosen: dict[str, dict[str, object]] = {}
    for scorer, runs, configured in (
        ("rerank", on, thresholds.rerank),
        ("cosine", off, thresholds.cosine),
    ):
        decisions = [
            (case.answerable, _abstains(runs[case.id], scorer=scorer, threshold=configured))
            for case in cases
        ]
        scores = abstention_scores(decisions)
        metrics[f"abstention recall ({scorer})"] = Metric(scores.recall, scores.n_unanswerable)
        metrics[f"abstention precision ({scorer})"] = Metric(scores.precision, len(cases))
        metrics[f"false-abstention rate ({scorer})"] = Metric(
            scores.false_rate, scores.n_answerable
        )
        rows = sweep([(case.answerable, _top_score(runs[case.id], scorer)) for case in cases])
        sweeps[scorer] = [
            {
                "threshold": row.threshold,
                "recall": row.recall,
                "false_rate": row.false_rate,
                "n_answerable": scores.n_answerable,
                "n_unanswerable": scores.n_unanswerable,
            }
            for row in rows
        ]
        gap = threshold_gap(rows)
        chosen[scorer] = {
            "configured": configured,
            # Rounded: a midpoint needs no more precision.
            "chosen": round(pick_threshold(rows), 4),
            # Any value strictly inside (gap_low, gap_high) makes the same decisions on the
            # golden set; test_config checks the configured default against these edges, since
            # the cosine edges move between runs (approximate HNSW).
            "gap_low": gap.low,
            "gap_high": gap.high,
            "false_rate": gap.false_rate,
            "scorer": scorer,
            "embedder": INDEX_MODEL_ID,
            "reranker": RERANK_MODEL_ID,
        }
    metrics["leak_count"] = Metric(leaks, len(retrieved))
    return EvalResult(
        suite="deterministic",
        metrics=metrics,
        models={"embedder": INDEX_MODEL_ID, "reranker": RERANK_MODEL_ID},
        thresholds=chosen,
        sweeps=sweeps,
    )


def _use_test_database(settings: Settings) -> tuple[Settings, str, str]:
    """Point this process, Alembic's env.py included, at the TEST database only.

    Returns the settings and the owner and app-role URLs to build engines from.
    """
    owner, app = settings.test_database_url, settings.test_app_database_url
    if owner is None or app is None:
        raise Refused("TEST_DATABASE_URL and TEST_APP_DATABASE_URL must be set")
    os.environ["DATABASE_URL"] = owner.get_secret_value()
    os.environ["APP_DATABASE_URL"] = app.get_secret_value()
    get_settings.cache_clear()
    updated = settings.model_copy(update={"database_url": owner, "app_database_url": app})
    return updated, owner.get_secret_value(), app.get_secret_value()


async def _maps(engine: AsyncEngine) -> tuple[dict[UUID, str], dict[UUID, UUID]]:
    """chunk ID → seed document key, and chunk ID → tenant, read per tenant under RLS."""
    doc_ids: dict[UUID, str] = {}
    tenant_of: dict[UUID, UUID] = {}
    for tenant in TENANTS:
        keys = {tenant.document_id(document): document.key for document in tenant.documents}
        async with tenant_session(engine, tenant.id) as session:
            rows = await session.execute(
                select(Chunk.id, Chunk.document_id).where(Chunk.tenant_id == tenant.id)
            )
            statuses = await session.execute(
                select(Document.status).where(Document.tenant_id == tenant.id)
            )
            if set(statuses.scalars()) != {"indexed"}:
                raise RuntimeError(f"not every {tenant.slug} seed document was indexed")
        for chunk_id, document_id in rows:
            doc_ids[chunk_id] = keys.get(document_id, "unknown")
            tenant_of[chunk_id] = tenant.id
    return doc_ids, tenant_of


async def run_deterministic(settings: Settings) -> EvalResult:
    """Reset, seed and index the test database, then evaluate retrieval (R16)."""
    # Before fastembed is imported: the eval must never download a model.
    os.environ["HF_HUB_OFFLINE"] = "1"
    missing = [name for name in MODEL_DIRS if not (settings.models_dir / name).is_dir()]
    if missing:
        raise Refused(f"models missing in {settings.models_dir}: run scripts/download_models.sh")
    settings, owner_url, app_url = _use_test_database(settings)

    # In threads: env.py calls asyncio.run(), which can't run inside this loop.
    alembic = Config(str(ALEMBIC_INI))
    await asyncio.to_thread(command.downgrade, alembic, "base")
    await asyncio.to_thread(command.upgrade, alembic, "head")
    # LangGraph's tables come from its own setup(), not Alembic, so `downgrade base` leaves them
    # (and any rows) behind: create them if missing and empty them.
    await setup_checkpoints(owner_url, truncate=True)

    owner = build_engine(owner_url)
    app = build_engine(app_url)
    try:
        await seed(
            owner,
            admin_password=secrets.token_urlsafe(24),
            now=utc_now(),
            job_max_attempts=settings.job_max_attempts,
        )
        models = ModelCache(settings)
        await Worker(app, settings, embedder_factory=models.embedder).drain()
        doc_ids, tenant_of = await _maps(app)

        embedder = await asyncio.to_thread(models.embedder)
        reranker = TimedReranker(await asyncio.to_thread(models.reranker))
        common = {
            "engine": app,
            "tenant_id": VELOURA.id,
            "embedder": embedder,
            "candidates": settings.retrieval_candidates,
            "top_k": settings.retrieval_top_k,
            "rrf_k": settings.rrf_k,
            "ef_search": settings.hnsw_ef_search,
        }
        retriever_on = ChunkRetriever(reranker=reranker, **common)
        retriever_off = ChunkRetriever(reranker=None, **common)
        result = await evaluate(
            load_retrieval(),
            retrieve_on=retriever_on.retrieve,
            retrieve_off=retriever_off.retrieve,
            doc_ids=doc_ids,
            tenant_of=tenant_of,
            tenant_id=VELOURA.id,
            thresholds=Thresholds(
                rerank=settings.abstain_min_rerank_score, cosine=settings.abstain_min_cosine
            ),
        )
        # The action scenarios (spec 06): scripted LLM, real graph, same seeded database.
        actions = await run_scenarios_on_database(settings, app)
        result.metrics.update(actions.metrics)
        if actions.failures:
            result.notes.append(
                "Action scenarios that did not match: " + ", ".join(actions.failures)
            )
    finally:
        await owner.dispose()
        await app.dispose()

    durations = reranker.durations_ms
    result.rerank_latency_ms = {
        "p50": statistics.median(durations),
        "p95": statistics.quantiles(durations, n=20)[-1] if len(durations) > 1 else durations[0],
        "n": len(durations),
    }
    return result
