"""Only answer text is ever yielded: reasoning never reaches a token (spec 04, AC16b)."""

from typing import Any

from langchain_core.messages import HumanMessage

from support.llms import ScriptedChatModel
from supportops.llm.factory import stream_answer

REASONING = "SECRET-REASONING the customer must never see"


class FakeTracker:
    """Stands in for LlmCallTracker: the scripted model isn't budgeted, so nothing is reserved."""

    sent_any = True
    all_pools_full = False
    recorded: str | None = None

    async def record(self, status: str) -> None:
        # Like the real tracker, only the first record counts.
        if self.recorded is None:
            self.recorded = status

    async def release_open(self) -> None:
        return None


async def collect(model: ScriptedChatModel, tracker: Any) -> list[str]:
    return [text async for text in stream_answer(model, [HumanMessage("hi")], tracker)]  # type: ignore[arg-type]


async def test_reasoning_in_either_form_never_reaches_the_text() -> None:
    model = ScriptedChatModel(pieces=["Returns are ", "accepted [1]."], reasoning=REASONING)
    tracker = FakeTracker()

    texts = await collect(model, tracker)

    assert texts == ["Returns are ", "accepted [1]."]
    assert all(REASONING not in text for text in texts)
    assert tracker.recorded == "ok"


async def test_empty_chunks_are_not_yielded() -> None:
    model = ScriptedChatModel(pieces=["", "Yes [1].", ""])

    assert await collect(model, FakeTracker()) == ["Yes [1]."]
