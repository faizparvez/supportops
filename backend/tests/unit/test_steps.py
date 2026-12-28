"""Which tool calls become steps under which reply (the pure grouping, no database)."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from supportops.chat.steps import Step, steps_by_message
from supportops.db.models import Message, ToolCall

START = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


def message(role: str, second: int) -> Message:
    return Message(id=uuid4(), role=role, created_at=START + timedelta(seconds=second))


def call(name: str, second: int) -> ToolCall:
    return ToolCall(
        id=uuid4(), tool_name=name, status="ok", created_at=START + timedelta(seconds=second)
    )


def test_a_failed_turns_tool_call_is_not_shown_on_the_retrys_answer() -> None:
    failed_question = message("user", 0)
    # The first turn ran a tool, then died: no assistant message was saved.
    failed_call = call("lookup_order", 1)
    retry_question = message("user", 10)
    retry_call = call("list_orders", 11)
    retry_answer = message("assistant", 12)

    grouped = steps_by_message(
        [failed_question, retry_question, retry_answer], [failed_call, retry_call]
    )

    assert grouped == {retry_answer.id: [Step(name="list_orders", status="ok")]}


def test_a_normal_turns_calls_go_to_its_reply_and_a_running_turns_calls_to_none() -> None:
    question, reply = message("user", 0), message("assistant", 5)
    running = call("create_ticket", 20)

    grouped = steps_by_message([question, reply], [call("lookup_order", 1), running])

    assert grouped == {reply.id: [Step(name="lookup_order", status="ok")]}
