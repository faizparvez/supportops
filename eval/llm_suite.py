"""The LLM suite: real answers on the dev database, measured from what the turns stored
(spec 04, R17; design Flow step 13). Local only: it spends free-tier requests.

It runs every chosen golden question as one Veloura demo customer, one conversation per
question, through the real `answer_turn`, then reads abstention, citation checks, fallbacks
and tokens from `TurnResult` and the `llm_calls` rows the turns wrote. The demo customer
expires an hour after the run starts, so the normal demo cleanup removes it.
"""

import statistics
import sys
import time
from collections.abc import Sequence
from datetime import timedelta
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from eval.dataset import RetrievalCase, load_retrieval
from eval.metrics import abstention_scores
from eval.results import EvalResult, Metric
from eval.run import Refused
from supportops.auth.dependencies import Principal
from supportops.auth.tokens import Role
from supportops.chat.events import ErrorEvent
from supportops.chat.handler import TurnRequest, TurnResult, answer_turn
from supportops.chat.ownership import load_owned_conversation
from supportops.chat.services import ChatServices
from supportops.clock import utc_now
from supportops.config import Settings
from supportops.db.engine import build_engine
from supportops.db.models import Chunk, LlmCall
from supportops.db.repositories.conversations import create_conversation
from supportops.db.repositories.tenants import get_tenant
from supportops.db.repositories.users import create_demo_customer
from supportops.db.session import tenant_session
from supportops.llm import budget
from supportops.llm.factory import build_answer_models, build_chain
from supportops.llm.pools import Pool
from supportops.retrieval.embedder import INDEX_MODEL_ID
from supportops.retrieval.models import ModelCache
from supportops.retrieval.reranker import RERANK_MODEL_ID
from supportops.seed.data import VELOURA

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel

    Slot = tuple[Pool, BaseChatModel]

EVAL_IP_HASH = "e" * 64  # not a real visitor: marks the eval's demo customer


def allowed_models(settings: Settings, *, allow_primary: bool = False) -> list[str]:
    """What `--model` may name: every Groq model after the primary, or Gemini (run alone).

    The primary is the demo's busiest pool, so the eval spends it only with `--allow-primary`
    (R17): that is the model serving traffic, so measuring it sometimes matters.
    """
    groq = settings.groq_answer_models if allow_primary else settings.groq_answer_models[1:]
    return [*groq, settings.gemini_answer_model]


def select_slots(
    slots: Sequence["Slot"], settings: Settings, model: str | None, *, allow_primary: bool = False
) -> list["Slot"]:
    """The eval's chain: from `model` (default: the second Groq model) to the last Groq model.

    Never Gemini as a fallback (Q2 decided): full Groq pools stop the run. Naming Gemini runs
    Gemini alone. The primary may start the chain only with `allow_primary`.
    """
    groq = [slot for slot in slots if slot[0].provider == "groq"]
    if model == settings.gemini_answer_model:
        return [slot for slot in slots if slot[0].model == model]
    start = model if model is not None else settings.groq_answer_models[1]
    names = [pool.model for pool, _ in groq]
    if start not in (names if allow_primary else names[1:]):
        allowed = allowed_models(settings, allow_primary=allow_primary)
        raise Refused(f"--model must be one of: {', '.join(allowed)}")
    return groq[names.index(start) :]


async def warn_if_primary(engine: AsyncEngine, settings: Settings, slots: Sequence["Slot"]) -> None:
    """Print, before the first call, how much of the demo's primary pool is already used today,
    when the chain includes it (only possible with `--allow-primary`)."""
    primary = settings.groq_answer_models[0]
    pool = next((pool for pool, _ in slots if pool.model == primary), None)
    if pool is None:
        return
    requests, tokens = await budget.pool_usage(engine, pool, now=utc_now())
    print(
        f"WARNING: --allow-primary spends the demo's primary pool {pool.key} "
        f"({requests} of {pool.daily_request_cap} requests, {tokens} of "
        f"{pool.daily_token_cap} tokens used today)",
        file=sys.stderr,
    )


async def count_indexed_chunks(engine: AsyncEngine) -> int:
    """Veloura's chunks embedded with the index model, read as the app role."""
    async with tenant_session(engine, VELOURA.id) as session:
        query = (
            select(func.count())
            .select_from(Chunk)
            .where(Chunk.tenant_id == VELOURA.id, Chunk.embedding_model == INDEX_MODEL_ID)
        )
        return int((await session.execute(query)).scalar_one())


def _pick(cases: list[RetrievalCase], ids: str | None) -> list[RetrievalCase]:
    if not ids:
        return cases
    wanted = [item.strip() for item in ids.split(",") if item.strip()]
    known = {case.id: case for case in cases}
    unknown = [item for item in wanted if item not in known]
    if unknown:
        raise Refused(f"unknown question IDs: {', '.join(unknown)}")
    return [known[item] for item in wanted]


async def run_llm(
    settings: Settings,
    *,
    ids: str | None,
    model: str | None,
    allow_primary: bool = False,
    repeat: int = 1,
) -> EvalResult:
    """Run the chosen questions (each `repeat` times) through real models; return the metrics."""
    if repeat < 1:
        raise Refused("--repeat must be 1 or more")
    if settings.groq_api_key is None:
        raise Refused("GROQ_API_KEY is not set")
    if settings.app_database_url is None:
        raise Refused("APP_DATABASE_URL is not set (the suite uses the dev database, app role)")
    slots = select_slots(
        build_answer_models(settings), settings, model, allow_primary=allow_primary
    )
    cases = _pick(load_retrieval(), ids)
    engine = build_engine(settings.app_database_url.get_secret_value())
    try:
        if await count_indexed_chunks(engine) == 0:
            raise Refused(
                "Veloura has no indexed chunks: run the seeder and `supportops.jobs --drain`"
            )
        await warn_if_primary(engine, settings, slots)
        return await _run_cases(engine, settings, slots, cases, repeat=repeat)
    finally:
        await engine.dispose()


async def _run_cases(
    engine: AsyncEngine,
    settings: Settings,
    slots: list["Slot"],
    cases: list[RetrievalCase],
    *,
    repeat: int,
) -> EvalResult:
    started = utc_now()
    async with tenant_session(engine, VELOURA.id) as session:
        tenant = await get_tenant(session, VELOURA.id)
        if tenant is None:
            raise Refused("Veloura is missing: run the seeder")
        customer = await create_demo_customer(
            session,
            VELOURA.id,
            ip_hash=EVAL_IP_HASH,
            now=started,
            expires_at=started + timedelta(hours=1),
        )
        tenant_name, tenant_settings = tenant.name, dict(tenant.settings)
    principal = Principal(tenant_id=VELOURA.id, user_id=customer.id, role=Role.CUSTOMER)
    pools = [pool for pool, _ in slots]
    services = ChatServices(
        models=ModelCache(settings),
        answer_chain=lambda: build_chain(slots),
        pools=lambda: list(pools),
    )

    rows: list[tuple[RetrievalCase, TurnResult, ErrorEvent | None]] = []
    for case in [case for case in cases for _ in range(repeat)]:
        async with tenant_session(engine, VELOURA.id) as session:
            created = await create_conversation(session, VELOURA.id, customer_id=customer.id)
            owned = await load_owned_conversation(session, principal, created.id)
        result = TurnResult()
        error: ErrorEvent | None = None
        request = TurnRequest(
            conversation=owned,
            principal=principal,
            content=case.question,
            started=time.perf_counter(),
            tenant_name=tenant_name,
            tenant_settings=tenant_settings,
        )
        async for event in answer_turn(
            request,
            engine=engine,
            settings=settings,
            services=services,
            clock=utc_now,
            result=result,
        ):
            if isinstance(event, ErrorEvent):
                error = event
        print(f"{case.id}: {_outcome(result, error)}")
        if error is not None and error.code == "budget_exhausted":
            raise Refused("budget_exhausted: the eval's Groq pools are full for today")
        rows.append((case, result, error))

    calls = await _llm_calls(engine, [r.llm_call_id for _, r, _ in rows if r.llm_call_id])
    return EvalResult(
        suite="llm",
        metrics=_metrics(rows, calls, per_question=repeat > 1),
        models={
            "chain": ",".join(pool.model for pool in pools),
            "embedder": INDEX_MODEL_ID,
            "reranker": RERANK_MODEL_ID if settings.reranker_enabled else "off",
        },
    )


def _outcome(result: TurnResult, error: ErrorEvent | None) -> str:
    if error is not None:
        return f"error {error.code}"
    return f"abstained ({result.reason})" if result.abstained else "answered"


async def _llm_calls(engine: AsyncEngine, call_ids: list[UUID]) -> list[LlmCall]:
    if not call_ids:
        return []
    async with tenant_session(engine, VELOURA.id) as session:
        query = select(LlmCall).where(LlmCall.tenant_id == VELOURA.id, LlmCall.id.in_(call_ids))
        return list((await session.execute(query)).scalars())


def _metrics(
    rows: list[tuple[RetrievalCase, TurnResult, ErrorEvent | None]],
    calls: list[LlmCall],
    *,
    per_question: bool = False,
) -> dict[str, Metric]:
    """Abstention (with the citation check counted as abstaining), citation checks among the
    answers a model wrote, fallback share and mean tokens per call, each with its n.

    With `per_question` (a `--repeat` run) it adds each question's citation-check failure share.
    """
    finished = [(case, result) for case, result, error in rows if error is None]
    scores = abstention_scores([(case.answerable, result.abstained) for case, result in finished])
    model_turns = [result for _, result in finished if result.llm_call_id is not None]
    failed_checks = sum(result.reason == "citation_check" for result in model_turns)
    ok_calls = [call for call in calls if call.status == "ok"]
    metrics: dict[str, Metric] = {
        "abstention recall": Metric(scores.recall, scores.n_unanswerable),
        "abstention precision": Metric(scores.precision, sum(r.abstained for _, r in finished)),
        "false abstention rate": Metric(scores.false_rate, scores.n_answerable),
        "citation validity": Metric(
            _share(len(model_turns) - failed_checks, len(model_turns)), len(model_turns)
        ),
        "citation-check failure share": Metric(
            _share(failed_checks, len(model_turns)), len(model_turns)
        ),
        "fallback use": Metric(
            _share(sum(call.fallback_used for call in ok_calls), len(ok_calls)), len(ok_calls)
        ),
        "mean tokens per call": Metric(
            statistics.fmean(c.prompt_tokens + c.completion_tokens for c in ok_calls)
            if ok_calls
            else 0.0,
            len(ok_calls),
        ),
        "turn errors": Metric(sum(error is not None for _, _, error in rows), len(rows)),
    }
    if per_question:
        for case_id in dict.fromkeys(case.id for case, _, _ in rows):
            turns = [
                result
                for case, result, error in rows
                if case.id == case_id and error is None and result.llm_call_id is not None
            ]
            failed = sum(result.reason == "citation_check" for result in turns)
            metrics[f"citation-check failure share: {case_id}"] = Metric(
                _share(failed, len(turns)), len(turns)
            )
    return metrics


def _share(part: int, whole: int) -> float:
    return part / whole if whole else 0.0
