"""What the graph remembers between turns (spec 06, R3, R4, R12).

State holds only plain, serializable values. Anything live (engine, models, clock) goes in
`TurnContext` instead, because the checkpointer writes the whole state to Postgres.
"""

from collections.abc import Sequence
from typing import Annotated, Literal, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages

from supportops.chat.events import AbstainReason

Intent = Literal["question", "order", "refund", "complaint", "human", "other"]


class RefundDraft(TypedDict):
    """What the customer has told us so far about a refund they want."""

    order_number: str | None
    reason: str | None  # truncated to 500 characters in code before it is stored


class Reply(TypedDict):
    """What the last node said, so the runner can finish the stream correctly."""

    message_id: str  # messages.id of the saved assistant message
    abstained: bool
    reason: AbstainReason | None
    failed: bool  # an error event was sent; the runner sends no `done`


class ConversationState(TypedDict, total=False):
    """The graph's checkpointed state. `total=False`: nodes return only the keys they change."""

    # Human and final AI messages only; each id is the matching messages.id, so `add_messages`
    # replaces a replayed message instead of duplicating it.
    messages: Annotated[list[AnyMessage], add_messages]
    tenant_id: str  # from OwnedConversation, set by the runner each turn
    customer_id: str  # same
    intent: Intent | None
    human_offered: bool  # set by every answering node
    pending_action: RefundDraft | None
    approval_id: str | None
    decision: Literal["approved", "rejected"] | None  # read from the approval ROW after resume
    agent_messages: list[AnyMessage]  # this turn's tool exchange; overwritten each turn
    reply: Reply | None  # reset each turn


def history_window[T](messages: Sequence[T], n: int) -> list[T]:
    """The last `n` messages in order: the model sees recent history, not the whole thread (R4)."""
    return list(messages[-n:]) if n > 0 else []
