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
    """Give each tool call to the first message saved at or after it, if that is a reply.

    A tool runs before the reply it helped write, so a normal turn's calls meet that assistant
    message first. A failed turn saves its calls but no reply: the next message at or after them
    is then the customer's retry, so they are dropped instead of landing on the retry's answer.
    A call after the last message (a turn still running) belongs to none yet. Both inputs
    arrive oldest first.
    """
    grouped: dict[UUID, list[Step]] = {}
    for call in tool_calls:
        owner = next((m for m in messages if m.created_at >= call.created_at), None)
        if owner is not None and owner.role == "assistant":
            grouped.setdefault(owner.id, []).append(Step(name=call.tool_name, status=call.status))
    return grouped
