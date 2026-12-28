"""The steps a customer sees under an assistant message: which tools ran, and how each ended.

Only a tool's name and outcome leave the server. Its arguments, result summary and latency stay
in the audit log for admins.
"""

from collections.abc import Sequence
from uuid import UUID

from pydantic import BaseModel

from supportops.db.models import Message, ToolCall


class Step(BaseModel):
    name: str
    status: str


def steps_by_message(
    messages: Sequence[Message], tool_calls: Sequence[ToolCall]
) -> dict[UUID, list[Step]]:
    """Give each tool call to the first assistant message saved at or after it.

    A tool runs before the reply it helped write, so that reply is the first assistant message
    whose `created_at` is not earlier than the call. A call after the last assistant message
    (a turn still running) belongs to none yet. Both inputs arrive oldest first.
    """
    assistants = [m for m in messages if m.role == "assistant"]
    grouped: dict[UUID, list[Step]] = {}
    for call in tool_calls:
        owner = next((m for m in assistants if m.created_at >= call.created_at), None)
        if owner is not None:
            grouped.setdefault(owner.id, []).append(Step(name=call.tool_name, status=call.status))
    return grouped
