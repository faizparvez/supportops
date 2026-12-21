"""What a chat turn sends to the client, as typed events and their SSE form (spec 04, R41).

No LangChain imports: the route maps events to SSE without loading the model stack.
"""

import json
from dataclasses import asdict, dataclass
from typing import Literal
from uuid import UUID

from sse_starlette import ServerSentEvent

AbstainReason = Literal["no_chunks", "low_score", "citation_check"]
ErrorCode = Literal["budget_exhausted", "provider_error", "internal"]

# Fixed texts: exception details go only to the server log, never to the client.
ERROR_MESSAGES: dict[str, str] = {
    "budget_exhausted": "The demo's daily AI budget is used up; try again tomorrow.",
    "provider_error": "The assistant is unavailable right now. Please try again.",
    "internal": "Something went wrong. Please try again.",
}


@dataclass(frozen=True)
class HumanOffer:
    label: str
    contact: str


@dataclass(frozen=True)
class TokenEvent:
    text: str


@dataclass(frozen=True)
class CitationEvent:
    label: int
    chunk_id: UUID
    document_id: UUID
    title: str
    excerpt: str


@dataclass(frozen=True)
class ReplaceEvent:
    """The streamed answer failed the citation check: show this text instead."""

    text: str
    reason: Literal["citation_check"]


@dataclass(frozen=True)
class SuggestionsEvent:
    items: list[str]
    human_offer: HumanOffer | None


@dataclass(frozen=True)
class DoneEvent:
    message_id: UUID
    abstained: bool
    reason: AbstainReason | None


@dataclass(frozen=True)
class ErrorEvent:
    code: ErrorCode
    message: str


ChatEvent = TokenEvent | CitationEvent | ReplaceEvent | SuggestionsEvent | DoneEvent | ErrorEvent

_NAMES: dict[type, str] = {
    TokenEvent: "token",
    CitationEvent: "citation",
    ReplaceEvent: "replace",
    SuggestionsEvent: "suggestions",
    DoneEvent: "done",
    ErrorEvent: "error",
}


def to_sse(event: ChatEvent) -> ServerSentEvent:
    """One SSE message: `event: <name>` and the event's fields as JSON (UUIDs as strings)."""
    return ServerSentEvent(data=json.dumps(asdict(event), default=str), event=_NAMES[type(event)])
