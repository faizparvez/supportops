"""Graph state helpers (spec 06, R4, R12, AC36, AC41): no database, no model."""

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph.message import add_messages

from supportops.graph.context import CallCounter, TurnCapReached
from supportops.graph.state import history_window


def test_call_counter_allows_exactly_its_cap() -> None:
    counter = CallCounter(4)

    for _ in range(4):
        counter.take()

    with pytest.raises(TurnCapReached):
        counter.take()


def test_call_counter_keeps_refusing_after_the_cap() -> None:
    counter = CallCounter(1)
    counter.take()

    for _ in range(3):
        with pytest.raises(TurnCapReached):
            counter.take()


def test_history_window_keeps_the_last_n_in_order() -> None:
    messages = [HumanMessage(content=f"m{i}", id=str(i)) for i in range(14)]

    window = history_window(messages, n=10)

    assert [m.content for m in window] == [f"m{i}" for i in range(4, 14)]


def test_history_window_returns_everything_when_shorter() -> None:
    messages = [HumanMessage(content="a", id="1"), AIMessage(content="b", id="2")]

    assert history_window(messages, n=10) == messages


def test_history_window_does_not_change_the_state_list() -> None:
    messages = [HumanMessage(content=f"m{i}", id=str(i)) for i in range(14)]

    history_window(messages, n=10)

    assert len(messages) == 14


def test_a_replayed_human_message_replaces_instead_of_duplicating() -> None:
    # The mechanism behind AC36: the runner gives each HumanMessage the id of its `messages`
    # row, so replaying the same input on a thread can't add the question twice.
    first = [HumanMessage(content="where is my order?", id="u1")]

    merged = add_messages(first, [HumanMessage(content="where is my order?", id="u1")])

    assert len(merged) == 1
    assert merged[0].id == "u1"
