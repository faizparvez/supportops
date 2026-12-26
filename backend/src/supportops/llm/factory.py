"""Build the answer models and the chain over them (spec 04, R19-R21; ADR-0007, ADR-0008).

The provider packages are imported inside the functions, so `import supportops.main` stays
light; they load on the first chat turn (R14).
"""

import contextlib
import logging
from collections.abc import AsyncGenerator, Sequence
from typing import TYPE_CHECKING, Any, Literal, cast

import anyio

from supportops.config import Settings
from supportops.llm.pools import Pool, answer_pools
from supportops.llm.tracker import BudgetExhausted, LlmCallTracker, LlmRole, ProviderError

if TYPE_CHECKING:
    from langchain_core.language_models import BaseChatModel
    from langchain_core.messages import BaseMessage, BaseMessageChunk
    from langchain_core.runnables import Runnable, RunnableConfig, RunnableWithFallbacks

    AnswerChain = RunnableWithFallbacks[list[BaseMessage], BaseMessageChunk]

logger = logging.getLogger(__name__)

# Output-token cap per role. The same number is the `max_tokens` of that role's models and part
# of its pool reservation (`estimate_tokens(prompt) + cap`), so a reservation always covers the
# worst case. `answer` comes from settings; the structured roles are added after a measurement
# (a reasoning model's thinking counts toward the cap, so a guess could cut the JSON off).
ROLE_MAX_OUTPUT: dict[str, int] = {
    "order_agent": 400,
    # Measured 2026-12-26 on openai/gpt-oss-20b, reasoning effort "low", with no cap (T19,
    # scripts/smoke_llm_chain.py --structured): classifier 23 completion tokens, details 42,
    # reasoning included, both `finish_reason == "stop"` and parsed, on one short message each.
    # The caps sit well above that: collect_details echoes the customer's reason (a message can
    # be 1000 characters, about 340 tokens) on top of its reasoning, and the classifier needs
    # room for longer reasoning. A result that still gets cut off falls through to the next model.
    "classifier": 300,
    "collect_details": 600,
}


def role_max_output(role: LlmRole, settings: Settings) -> int:
    """The output cap of a role's calls, for `max_tokens` and for the reservation estimate."""
    if role == "answer":
        return settings.llm_answer_max_tokens
    return ROLE_MAX_OUTPUT[role]


def build_answer_models(
    settings: Settings, *, max_tokens: int | None = None
) -> list[tuple[Pool, "BaseChatModel"]]:
    """One configured chat model per pool, in chain order.

    Every model gets `max_retries=0`: a retry would be a request the pool never counted, and the
    chain's next model is the retry. Keys come from Settings and are passed explicitly: the
    clients would otherwise look in the process environment, which settings never fill from
    `.env`. `max_tokens` is the role's output cap (default: the answer's).
    """
    from langchain_google_genai import ChatGoogleGenerativeAI
    from langchain_groq import ChatGroq

    if settings.groq_api_key is None:
        raise RuntimeError("GROQ_API_KEY is not set")
    cap = settings.llm_answer_max_tokens if max_tokens is None else max_tokens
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
                max_tokens=cap,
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
                max_tokens=cap,
                timeout=settings.llm_request_timeout_seconds,
                max_retries=0,
                thinking_level="minimal",
            )
        slots.append((pool, model))
    return slots


def build_chain(slots: Sequence[tuple[Pool, "Runnable[Any, Any]"]]) -> "AnswerChain":
    """Wrap each model in its pool's `BudgetedModel` and chain them with `.with_fallbacks()`.

    Positions count from the first slot given, so `fallback_used` means "not this chain's first".
    """
    from supportops.llm.budgeted import BudgetedModel

    if not slots:
        raise ValueError("the chain needs at least one model")
    wrapped = [BudgetedModel(model, pool, position) for position, (pool, model) in enumerate(slots)]
    return wrapped[0].with_fallbacks(wrapped[1:])


# The roles that return a schema, with the model they start at (Q2: the smallest Groq model, so
# the primary's small daily pool is kept for answers and the order agent).
STRUCTURED_ROLES = ("classifier", "collect_details")
STRUCTURED_START = "openai/gpt-oss-20b"


def chain_pools(chain: "AnswerChain") -> list[Pool]:
    """The pools of a chain's models, in chain order (the tracker's refused-row and full check)."""
    return [slot.pool for slot in (chain.runnable, *chain.fallbacks)]  # type: ignore[attr-defined]


def estimate_call_tokens(
    messages: "Sequence[BaseMessage]", role: LlmRole, settings: Settings
) -> int:
    """What one call of `role` may use at most: its prompt plus its OWN output cap.

    The reservation must not borrow the answer's cap: a classifier call reserves a few hundred
    tokens, not the answer's 800, so a day's pool is not drained by the small calls.
    """
    from supportops.chat.prompt import estimate_tokens

    prompt = sum(estimate_tokens(str(message.content)) for message in messages)
    return prompt + role_max_output(role, settings)


def get_model(role: LlmRole, settings: Settings, *, start_at: str | None = None) -> "AnswerChain":
    """The chain for a role. `start_at` (the eval's `--model`) drops the models before that ID.

    `answer` streams plain text. `order_agent` binds the two order tools to every model, so a
    model can answer with a tool call. `classifier` and `collect_details` return a schema:
    their chains start at the smallest Groq model and fall through to Gemini.
    """
    slots = build_answer_models(settings, max_tokens=role_max_output(role, settings))
    if role in STRUCTURED_ROLES:
        start_at = start_at or STRUCTURED_START
    if start_at is not None:
        names = [pool.model for pool, _ in slots]
        if start_at not in names:
            raise ValueError(f"{start_at!r} is not in the {role} chain")
        slots = slots[names.index(start_at) :]
    if role == "order_agent":
        from supportops.graph.tools import ListOrdersArgs, LookupOrderArgs

        # bind_tools only describes the tools to the model. Running them is our executor's job,
        # which is how the scope is injected from state instead of from the model's arguments.
        with_tools = [
            (pool, model.bind_tools([LookupOrderArgs, ListOrdersArgs])) for pool, model in slots
        ]
        return build_chain(with_tools)
    if role in STRUCTURED_ROLES:
        schema = _structured_schema(role)
        # include_raw keeps the raw message next to the parsed object, so BudgetedModel can read
        # the token usage and the finish reason (a cut-off JSON falls through to the next model).
        structured = [
            (
                pool,
                model.with_structured_output(schema, method="json_schema", include_raw=True),
            )
            for pool, model in slots
        ]
        return build_chain(structured)
    return build_chain(slots)


def _structured_schema(role: str) -> type:
    """The pydantic schema of a structured role (imported late: the graph imports this module)."""
    if role == "classifier":
        from supportops.graph.nodes.classify import IntentResult

        return IntentResult
    from supportops.graph.nodes.refund import RefundDetails

    return RefundDetails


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
        await _release_interrupted(tracker)


async def invoke_model(
    chain: "Runnable[list[BaseMessage], Any]",
    messages: "list[BaseMessage]",
    tracker: LlmCallTracker,
) -> Any:
    """The non-streaming twin of `stream_answer`: one call, one `llm_calls` row.

    Used by the classifier, the order agent and the refund-details extractor, whose results are
    whole objects (a schema or a tool call), not text for the customer. The failure mapping is
    the same: every pool full is BudgetExhausted (`refused` row), anything else, including a
    structured result that no model in the chain could produce, is ProviderError (`error` row).
    """
    config: RunnableConfig = {"configurable": {"llm_tracker": tracker}}
    try:
        try:
            result = await chain.ainvoke(messages, config=config)
        except Exception as error:
            if tracker.all_pools_full:
                await _record_quietly(tracker, "refused")
                raise BudgetExhausted from error
            await _record_quietly(tracker, "error")
            raise ProviderError from error
        await tracker.record("ok")
        return result
    finally:
        await _release_interrupted(tracker)


async def _release_interrupted(tracker: LlmCallTracker) -> None:
    """Give back what a cancelled call still holds, and write its row if none was written.

    Shielded: on a disconnect anyio cancels every unshielded await, and the reservation would
    stay held for the rest of the day.
    """
    with anyio.CancelScope(shield=True):
        try:
            await tracker.release_open()
            # Only writes if nothing was recorded yet: a cancelled or closed call.
            await tracker.record("error")
        except Exception:
            logger.exception("Releasing an interrupted LLM call failed")


async def _record_quietly(tracker: LlmCallTracker, status: Literal["error", "refused"]) -> None:
    """Write the failure row without letting a database error hide the real failure."""
    try:
        await tracker.record(status)
    except Exception:
        logger.exception("Recording a failed LLM call failed")
