"""Build the answer models and the chain over them (spec 04, R19-R21; ADR-0007, ADR-0008).

The provider packages are imported inside the functions, so `import supportops.main` stays
light; they load on the first chat turn (R14).
"""

import contextlib
import logging
from collections.abc import AsyncGenerator, Sequence
from typing import TYPE_CHECKING, Literal, cast

import anyio

from supportops.config import Settings
from supportops.llm.pools import Pool, answer_pools
from supportops.llm.tracker import BudgetExhausted, LlmCallTracker, ProviderError

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel
    from langchain_core.messages import BaseMessage, BaseMessageChunk
    from langchain_core.runnables import Runnable, RunnableConfig, RunnableWithFallbacks

    AnswerChain = RunnableWithFallbacks[list[BaseMessage], BaseMessageChunk]

logger = logging.getLogger(__name__)


def build_answer_models(settings: Settings) -> list[tuple[Pool, "BaseChatModel"]]:
    """One configured chat model per pool, in chain order.

    Every model gets `max_retries=0`: a retry would be a request the pool never counted, and the
    chain's next model is the retry. Keys come from Settings and are passed explicitly: the
    clients would otherwise look in the process environment, which settings never fill from
    `.env`.
    """
    from langchain_google_genai import ChatGoogleGenerativeAI
    from langchain_groq import ChatGroq

    if settings.groq_api_key is None:
        raise RuntimeError("GROQ_API_KEY is not set")
    slots: list[tuple[Pool, BaseChatModel]] = []
    for pool in answer_pools(settings):
        if pool.provider == "groq":
            # Reasoning must never reach the answer text. gpt-oss sends it in a separate field
            # unless told not to send it at all; other Groq reasoning models (Qwen) default to
            # `raw`, which puts <think> text inside the content, so they get `hidden`.
            reasoning: dict[str, object] = (
                {"model_kwargs": {"include_reasoning": False}}
                if pool.model.startswith("openai/gpt-oss")
                else {"reasoning_format": "hidden"}
            )
            model: BaseChatModel = ChatGroq(
                model=pool.model,
                api_key=settings.groq_api_key,
                temperature=settings.llm_answer_temperature,
                max_tokens=settings.llm_answer_max_tokens,
                timeout=settings.llm_request_timeout_seconds,
                max_retries=0,
                reasoning_effort=settings.groq_reasoning_effort,
                **reasoning,
            )
        else:
            model = ChatGoogleGenerativeAI(
                model=pool.model,
                api_key=settings.google_api_key,
                temperature=settings.llm_answer_temperature,
                max_tokens=settings.llm_answer_max_tokens,
                timeout=settings.llm_request_timeout_seconds,
                max_retries=0,
                thinking_level="minimal",
            )
        slots.append((pool, model))
    return slots


def build_chain(slots: Sequence[tuple[Pool, "BaseChatModel"]]) -> "AnswerChain":
    """Wrap each model in its pool's `BudgetedModel` and chain them with `.with_fallbacks()`.

    Positions count from the first slot given, so `fallback_used` means "not this chain's first".
    """
    from supportops.llm.budgeted import BudgetedModel

    if not slots:
        raise ValueError("the chain needs at least one model")
    wrapped = [BudgetedModel(model, pool, position) for position, (pool, model) in enumerate(slots)]
    return wrapped[0].with_fallbacks(wrapped[1:])


def get_model(
    role: Literal["answer"], settings: Settings, *, start_at: str | None = None
) -> "AnswerChain":
    """The chain for a role. `start_at` (the eval's `--model`) drops the models before that ID."""
    slots = build_answer_models(settings)
    if start_at is not None:
        names = [pool.model for pool, _ in slots]
        if start_at not in names:
            raise ValueError(f"{start_at!r} is not in the {role} chain")
        slots = slots[names.index(start_at) :]
    return build_chain(slots)


async def stream_answer(
    chain: "Runnable[list[BaseMessage], BaseMessageChunk]",
    messages: "list[BaseMessage]",
    tracker: LlmCallTracker,
) -> AsyncGenerator[str]:
    """Stream only the answer text of one call, and write its one `llm_calls` row.

    `chunk.text` keeps text blocks only, so reasoning never reaches the customer. A failure
    because every slot's pool was full is BudgetExhausted (a `refused` row); any other failure,
    including a database error while reserving, is ProviderError (an `error` row). The
    `finally` is shielded: on a disconnect, anyio cancels every unshielded await, and the
    reservation would stay held for the rest of the day.
    """
    config: RunnableConfig = {"configurable": {"llm_tracker": tracker}}
    try:
        try:
            chunks = cast(
                "AsyncGenerator[BaseMessageChunk]", chain.astream(messages, config=config)
            )
            async with contextlib.aclosing(chunks) as stream:
                async for chunk in stream:
                    text = chunk.text
                    if text:
                        yield text
        except Exception as error:
            if tracker.all_pools_full:
                await _record_quietly(tracker, "refused")
                raise BudgetExhausted from error
            await _record_quietly(tracker, "error")
            raise ProviderError from error
        await tracker.record("ok")
    finally:
        with anyio.CancelScope(shield=True):
            try:
                await tracker.release_open()
                # Only writes if nothing was recorded yet: a cancelled or closed stream.
                await tracker.record("error")
            except Exception:
                logger.exception("Releasing an interrupted LLM call failed")


async def _record_quietly(tracker: LlmCallTracker, status: Literal["error", "refused"]) -> None:
    """Write the failure row without letting a database error hide the real failure."""
    try:
        await tracker.record(status)
    except Exception:
        logger.exception("Recording a failed LLM call failed")
