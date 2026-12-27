"""A scripted chat model: real LangChain streaming, no provider, no network (spec 04, R54)."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from typing import Any

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessageChunk, BaseMessage
from langchain_core.messages.ai import UsageMetadata
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable, RunnableConfig
from pydantic import Field


class RateLimitLikeError(Exception):
    """Looks like a provider's 429 (groq.RateLimitError) without importing the SDK."""

    status_code = 429


class ScriptedChatModel(BaseChatModel):
    """Streams the given text pieces, and can fail, hang or emit reasoning on cue.

    - `fail_before`: raised before the first chunk (with_fallbacks then tries the next model).
    - `fail_after`: after that many pieces, raise `RateLimitLikeError` (no fallback any more).
    - `hang_after`: after that many pieces, wait forever (for cancellation tests).
    - `delay`: seconds to wait before the first piece (a slow model, for concurrency tests).
    - `usage`: attached to a final empty chunk, as providers report it at the end.
    - `reasoning`: sent first, both as `additional_kwargs["reasoning_content"]` and as a
      `{"type": "reasoning"}` content block, the two ways providers deliver it.
    `calls` counts how many times a stream was started; `seen` keeps the last input.
    """

    pieces: list[str] = Field(default_factory=lambda: ["Returns are accepted within 30 days [1]."])
    fail_before: Any = None
    fail_after: int | None = None
    hang_after: int | None = None
    delay: float = 0.0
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
        if self.delay:
            await asyncio.sleep(self.delay)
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


class ScriptedRunnable(Runnable[Any, Any]):
    """A non-streaming slot for the chain: returns one ready result, raises, or hangs on cue.

    Structured-output slots return `{"raw": AIMessage, "parsed": ..., "parsing_error": ...}`, so
    a test builds exactly the truncated or unparsed shapes LangChain would hand back.
    `started` is set when the call begins, so a test can cancel it mid-flight.
    """

    def __init__(
        self,
        result: Any = None,
        *,
        error: Exception | None = None,
        hang: bool = False,
        started: asyncio.Event | None = None,
    ) -> None:
        self.result, self.error, self.hang, self.started = result, error, hang, started
        self.calls = 0

    def invoke(self, input: Any, config: RunnableConfig | None = None, **kwargs: Any) -> Any:
        raise NotImplementedError("async only")

    async def ainvoke(self, input: Any, config: RunnableConfig | None = None, **kwargs: Any) -> Any:
        self.calls += 1
        if self.started is not None:
            self.started.set()
        if self.error is not None:
            raise self.error
        if self.hang:
            await asyncio.sleep(3600)
        return self.result


class ScriptedSteps(Runnable[Any, Any]):
    """A non-streaming slot that gives a different result on each call (the graph's chains).

    Each step is a ready result, an exception to raise, or `HANG` to wait forever (after
    setting `started`, so a test can cancel mid-call). With `repeat_last` the last step repeats
    for ever, which is how a test models an agent that keeps asking for tools. `seen` keeps
    every input, so a test can read the prompts.
    """

    HANG = object()

    def __init__(
        self,
        *steps: Any,
        repeat_last: bool = False,
        started: asyncio.Event | None = None,
    ) -> None:
        self.steps, self.repeat_last, self.started = list(steps), repeat_last, started
        self.calls = 0
        self.seen: list[Any] = []

    def invoke(self, input: Any, config: RunnableConfig | None = None, **kwargs: Any) -> Any:
        raise NotImplementedError("async only")

    async def ainvoke(self, input: Any, config: RunnableConfig | None = None, **kwargs: Any) -> Any:
        self.seen.append(input)
        index = self.calls if self.calls < len(self.steps) else len(self.steps) - 1
        if self.calls >= len(self.steps) and not self.repeat_last:
            raise AssertionError("the script ran out of steps")
        self.calls += 1
        step = self.steps[index]
        if self.started is not None:
            self.started.set()
        if step is self.HANG:
            await asyncio.sleep(3600)
        if isinstance(step, Exception):
            raise step
        return step


def intent_steps(*intents: str, repeat_last: bool = False) -> ScriptedSteps:
    """A scripted classifier: one structured result per call, an intent name or an Exception."""
    from supportops.graph.nodes.classify import IntentResult

    steps = [
        item if isinstance(item, Exception) else structured_result(IntentResult(intent=item))
        for item in intents
    ]
    return ScriptedSteps(*steps, repeat_last=repeat_last)


def details_steps(
    *details: dict[str, str | None] | Exception, repeat_last: bool = False
) -> ScriptedSteps:
    """A scripted refund-details extractor: one `{order_number, reason}` per call, or an error."""
    from supportops.graph.nodes.refund import RefundDetails

    steps = [
        item if isinstance(item, Exception) else structured_result(RefundDetails(**item))
        for item in details
    ]
    return ScriptedSteps(*steps, repeat_last=repeat_last)


def tool_call_message(name: str, args: dict[str, Any], call_id: str = "call-1") -> Any:
    """What an agent model returns when it wants a tool to run."""
    from langchain_core.messages import AIMessage

    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


def structured_result(
    parsed: Any, *, finish_reason: str = "stop", tokens: tuple[int, int] = (100, 20)
) -> dict[str, Any]:
    """What `with_structured_output(..., include_raw=True)` returns."""
    from langchain_core.messages import AIMessage

    raw = AIMessage(
        content="{}",
        usage_metadata=usage(*tokens),
        response_metadata={"finish_reason": finish_reason},
    )
    return {"raw": raw, "parsed": parsed, "parsing_error": None}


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
