"""A scripted chat model: real LangChain streaming, no provider, no network (spec 04, R54)."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from typing import Any

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessageChunk, BaseMessage
from langchain_core.messages.ai import UsageMetadata
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from pydantic import Field


class RateLimitLikeError(Exception):
    """Looks like a provider's 429 (groq.RateLimitError) without importing the SDK."""

    status_code = 429


class ScriptedChatModel(BaseChatModel):
    """Streams the given text pieces, and can fail, hang or emit reasoning on cue.

    - `fail_before`: raised before the first chunk (with_fallbacks then tries the next model).
    - `fail_after`: after that many pieces, raise `RateLimitLikeError` (no fallback any more).
    - `hang_after`: after that many pieces, wait forever (for cancellation tests).
    - `usage`: attached to a final empty chunk, as providers report it at the end.
    - `reasoning`: sent first, both as `additional_kwargs["reasoning_content"]` and as a
      `{"type": "reasoning"}` content block, the two ways providers deliver it.
    `calls` counts how many times a stream was started; `seen` keeps the last input.
    """

    pieces: list[str] = Field(default_factory=lambda: ["Returns are accepted within 30 days [1]."])
    fail_before: Any = None
    fail_after: int | None = None
    hang_after: int | None = None
    usage: UsageMetadata | None = None
    reasoning: str | None = None
    calls: int = 0
    seen: list[BaseMessage] = Field(default_factory=list)
    sent: asyncio.Event | None = None

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise NotImplementedError("stream only")

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        raise NotImplementedError("async only")

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        self.calls += 1
        self.seen = list(messages)
        if self.fail_before is not None:
            raise self.fail_before
        if self.reasoning is not None:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="", additional_kwargs={"reasoning_content": self.reasoning}
                )
            )
            yield ChatGenerationChunk(
                message=AIMessageChunk(content=[{"type": "reasoning", "reasoning": self.reasoning}])
            )
        for index, piece in enumerate(self.pieces):
            if self.fail_after is not None and index == self.fail_after:
                raise RateLimitLikeError("scripted failure mid-stream")
            if self.hang_after is not None and index == self.hang_after:
                await asyncio.sleep(3600)
            yield ChatGenerationChunk(message=AIMessageChunk(content=piece))
            if self.sent is not None:
                self.sent.set()
        if self.usage is not None:
            yield ChatGenerationChunk(message=AIMessageChunk(content="", usage_metadata=self.usage))


def usage(prompt: int, completion: int) -> UsageMetadata:
    """A provider-style usage report."""
    return UsageMetadata(
        input_tokens=prompt, output_tokens=completion, total_tokens=prompt + completion
    )


def llm_call_rows(
    conn: Any, tenant_id: Any, *, exclude: frozenset[Any] = frozenset()
) -> list[dict[str, Any]]:
    """The tenant's llm_calls rows, oldest first, read with the tenant set (CI's owner is
    subject to forced RLS) and filtered explicitly (Neon's owner bypasses it)."""
    from support.tenants import set_tenant

    with conn.transaction():
        set_tenant(conn, tenant_id)
        cursor = conn.execute(
            "SELECT id, conversation_id, role, provider, model, prompt_tokens, completion_tokens,"
            " usage_reported, latency_ms, fallback_used, status FROM llm_calls"
            " WHERE tenant_id = %s ORDER BY created_at, id",
            (tenant_id,),
        )
        names = [column.name for column in cursor.description]
        rows = [dict(zip(names, row, strict=True)) for row in cursor]
    return [row for row in rows if row["id"] not in exclude]
