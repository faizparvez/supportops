"""Typed chat events and their SSE form (spec 04, R41; spec 06, R11, R12, R20)."""

import json
import subprocess
import sys
from uuid import UUID

import pytest

from supportops.chat.events import (
    ERROR_MESSAGES,
    AwaitingApprovalEvent,
    CitationEvent,
    DoneEvent,
    ErrorEvent,
    HumanOffer,
    ReplaceEvent,
    SuggestionsEvent,
    TokenEvent,
    ToolCallEvent,
    to_sse,
)

CHUNK, DOC, MESSAGE = UUID(int=1), UUID(int=2), UUID(int=3)
OFFER = HumanOffer(label="Talk to a person", contact="help@veloura.example")


@pytest.mark.parametrize(
    ("event", "name", "data"),
    [
        (TokenEvent(text="Hi"), "token", {"text": "Hi"}),
        (
            CitationEvent(label=1, chunk_id=CHUNK, document_id=DOC, title="T", excerpt="E"),
            "citation",
            {
                "label": 1,
                "chunk_id": str(CHUNK),
                "document_id": str(DOC),
                "title": "T",
                "excerpt": "E",
            },
        ),
        (
            ReplaceEvent(text="nope", reason="citation_check"),
            "replace",
            {"text": "nope", "reason": "citation_check"},
        ),
        (
            SuggestionsEvent(items=["a", "b"], human_offer=None),
            "suggestions",
            {"items": ["a", "b"], "human_offer": None},
        ),
        (
            SuggestionsEvent(items=[], human_offer=OFFER),
            "suggestions",
            {
                "items": [],
                "human_offer": {"label": "Talk to a person", "contact": "help@veloura.example"},
            },
        ),
        (
            DoneEvent(message_id=MESSAGE, abstained=True, reason="low_score"),
            "done",
            {"message_id": str(MESSAGE), "abstained": True, "reason": "low_score"},
        ),
        (
            DoneEvent(message_id=MESSAGE, abstained=False, reason=None),
            "done",
            {"message_id": str(MESSAGE), "abstained": False, "reason": None},
        ),
        (
            ToolCallEvent(name="lookup_order", status="ok"),
            "tool_call",
            {"name": "lookup_order", "status": "ok"},
        ),
        (
            ToolCallEvent(name="request_refund", status="refused"),
            "tool_call",
            {"name": "request_refund", "status": "refused"},
        ),
        (AwaitingApprovalEvent(), "awaiting_approval", {}),
        (
            ErrorEvent(code="internal", message=ERROR_MESSAGES["internal"]),
            "error",
            {"code": "internal", "message": "Something went wrong. Please try again."},
        ),
    ],
)
def test_each_event_has_its_sse_name_and_json_fields(
    event: object, name: str, data: object
) -> None:
    sse = to_sse(event)  # type: ignore[arg-type]

    assert sse.event == name
    assert json.loads(sse.data) == data


def test_error_messages_are_fixed_constants() -> None:
    assert ERROR_MESSAGES == {
        "budget_exhausted": "The demo's daily AI budget is used up; try again tomorrow.",
        "provider_error": "The assistant is unavailable right now. Please try again.",
        "internal": "Something went wrong. Please try again.",
        "unavailable": (
            "The assistant is temporarily unavailable. Please try again, or ask for a person."
        ),
    }


def test_events_import_no_langchain() -> None:
    code = (
        "import sys, supportops.chat.events;"
        " print(any(m.startswith('langchain') for m in sys.modules))"
    )

    result = subprocess.run(  # noqa: S603 - fixed argv: this interpreter and a constant script
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )

    assert result.stdout.strip() == "False"
