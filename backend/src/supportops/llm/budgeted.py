"""A chain model that reserves from its own pool before each request (spec 04, R20, R26, R27;
ADR-0018). Spec 06 adds `ainvoke`, the non-streaming twin used by the graph's classifier,
order agent and refund-details calls.

`.with_fallbacks()` moves to the next runnable when one raises before its first chunk. So a
full pool (PoolFull) and a provider error before the first chunk both fall through, and the
fallback behaviour stays LangChain's own instead of a hand-written loop.
"""

import time
from collections.abc import AsyncIterator, Callable
from typing import Any

from langchain_core.messages import BaseMessage, BaseMessageChunk
from langchain_core.messages.ai import UsageMetadata, add_usage
from langchain_core.runnables import Runnable, RunnableConfig

from supportops.llm.pools import Pool
from supportops.llm.tracker import LlmCallTracker


class StructuredOutputFailed(Exception):
    """A structured-output call came back cut off or unparsed, so the next model should try."""


def result_usage(result: Any) -> UsageMetadata | None:
    """The token usage of a call's result: a message, or a structured result's `raw` message."""
    message = result["raw"] if isinstance(result, dict) and "raw" in result else result
    return getattr(message, "usage_metadata", None)


def _structured_failure(result: Any) -> str | None:
    """Why a `with_structured_output(include_raw=True)` result is unusable, or None if fine.

    Reasoning models spend completion tokens on thinking, so a small output cap can cut the
    JSON off (`finish_reason == "length"`); a model can also just return text that is not
    the schema (`parsed is None`). Either way the tokens were spent, and a different model
    may do better.
    """
    if not (isinstance(result, dict) and "raw" in result):
        return None
    metadata = getattr(result["raw"], "response_metadata", None) or {}
    if metadata.get("finish_reason") == "length":
        return "truncated"
    if result.get("parsed") is None:
        return "unparsed"
    return None


class BudgetedModel(Runnable[list[BaseMessage], Any]):
    """Composition, not a subclass: it holds the vendor runnable, so it works for any provider.

    `model` is usually a chat model; for structured output or tools it is the chat model with
    that binding applied.
    """

    def __init__(
        self,
        model: Runnable[list[BaseMessage], Any],
        pool: Pool,
        position: int,
        usage_of: Callable[[Any], UsageMetadata | None] = result_usage,
    ) -> None:
        self.model = model
        self.pool = pool
        self.position = position
        self.usage_of = usage_of

    async def astream(
        self,
        input: list[BaseMessage],
        config: RunnableConfig | None = None,
        **kwargs: Any | None,
    ) -> AsyncIterator[BaseMessageChunk]:
        """Reserve, stream, then settle with the summed usage; on an error release and re-raise.

        A cancellation (not an Exception) leaves the reservation open on purpose: the caller's
        shielded `release_open()` gives it back.
        """
        tracker: LlmCallTracker = (config or {}).get("configurable", {})["llm_tracker"]
        reservation = await tracker.reserve(self.pool)  # PoolFull: nothing was sent
        started = time.perf_counter()
        usage: UsageMetadata | None = None
        try:
            async for chunk in self.model.astream(input, config, **kwargs):
                chunk_usage = getattr(chunk, "usage_metadata", None)
                if chunk_usage:
                    # Groq reports once at the end, Gemini a delta per chunk: summing fits both.
                    usage = chunk_usage if usage is None else add_usage(usage, chunk_usage)
                yield chunk
        except Exception as error:
            tracker.attempt_failed(self.pool, error)
            await tracker.release(reservation)
            raise
        await tracker.settle(
            reservation,
            usage,
            position=self.position,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

    async def ainvoke(
        self,
        input: list[BaseMessage],
        config: RunnableConfig | None = None,
        **kwargs: Any,
    ) -> Any:
        """Reserve, call once, settle with the reported usage; on an error release and re-raise.

        A structured result that was cut off or not parsed settles its usage first (the provider
        did spend those tokens), then raises StructuredOutputFailed so the chain tries the next
        model. A cancellation leaves the reservation open for the caller's shielded release.
        """
        tracker: LlmCallTracker = (config or {}).get("configurable", {})["llm_tracker"]
        reservation = await tracker.reserve(self.pool)  # PoolFull: nothing was sent
        started = time.perf_counter()
        try:
            result = await self.model.ainvoke(input, config, **kwargs)
        except Exception as error:
            tracker.attempt_failed(self.pool, error)
            await tracker.release(reservation)
            raise
        await tracker.settle(
            reservation,
            self.usage_of(result),
            position=self.position,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
        failure = _structured_failure(result)
        if failure is not None:
            failed = StructuredOutputFailed(failure)
            tracker.attempt_failed(self.pool, failed)
            raise failed
        return result

    def invoke(
        self, input: list[BaseMessage], config: RunnableConfig | None = None, **kwargs: Any
    ) -> Any:
        """Not supported: the chat path is async."""
        raise NotImplementedError("async only")
