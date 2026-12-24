"""A chain model that reserves from its own pool before each request (spec 04, R20, R26, R27;
ADR-0018).

`.with_fallbacks()` moves to the next runnable when one raises before its first chunk. So a
full pool (PoolFull) and a provider error before the first chunk both fall through, and the
fallback behaviour stays LangChain's own instead of a hand-written loop.
"""

import time
from collections.abc import AsyncIterator
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, BaseMessageChunk
from langchain_core.messages.ai import UsageMetadata, add_usage
from langchain_core.runnables import Runnable, RunnableConfig

from supportops.llm.pools import Pool
from supportops.llm.tracker import LlmCallTracker


class BudgetedModel(Runnable[list[BaseMessage], BaseMessageChunk]):
    """Composition, not a subclass: it holds the vendor model, so it works for any provider."""

    def __init__(self, model: BaseChatModel, pool: Pool, position: int) -> None:
        self.model = model
        self.pool = pool
        self.position = position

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

    def invoke(
        self, input: list[BaseMessage], config: RunnableConfig | None = None, **kwargs: Any
    ) -> BaseMessageChunk:
        """Not supported: answers are always streamed."""
        raise NotImplementedError("stream only")
