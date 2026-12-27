"""Wire the nodes into a graph, one phase at a time (spec 06).

Only the runner compiles the result, with the checkpointer. LangGraph is imported inside the
function so importing this module stays cheap.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING, Literal

# Imported for real, not under TYPE_CHECKING: LangGraph reads the router's type hints at runtime.
from supportops.graph.state import ConversationState

END = "__end__"  # LangGraph's END constant, spelled out so routing is importable without it

if TYPE_CHECKING:
    from langgraph.graph import StateGraph

    from supportops.graph.context import TurnContext


def build_graph(
    phase: Literal["A", "B", "C"] = "C",
) -> "StateGraph[ConversationState, TurnContext, ConversationState, ConversationState]":
    """The uncompiled graph for a build phase.

    Phase A is the M3 answer alone: `START → rag_answer → END`.
    """
    from langgraph.graph import START, StateGraph

    from supportops.graph.context import TurnContext
    from supportops.graph.nodes.rag import rag_answer

    graph = StateGraph(ConversationState, context_schema=TurnContext)
    graph.add_node("rag_answer", rag_answer)
    if phase == "A":
        graph.add_edge(START, "rag_answer")
        graph.add_edge("rag_answer", END)
        return graph
    if phase in ("B", "C"):
        from supportops.graph.nodes.classify import classify_intent
        from supportops.graph.nodes.escalate import escalate, refund_fallback
        from supportops.graph.nodes.orders import order_agent, order_tools, route_after_agent
        from supportops.graph.nodes.replies import fixed_reply

        graph.add_node("classify_intent", classify_intent)
        graph.add_node("fixed_reply", fixed_reply)
        graph.add_node("escalate", escalate)
        if phase == "B":
            graph.add_node("refund_fallback", refund_fallback)
        graph.add_node("order_agent", order_agent)
        graph.add_node("order_tools", order_tools)
        # The agent and the tools alternate until the agent answers (or the call cap ends it).
        graph.add_conditional_edges("order_agent", route_after_agent, ["order_tools", END])
        graph.add_edge("order_tools", "order_agent")
        graph.add_edge(START, "classify_intent")
        intent_nodes = INTENT_NODE if phase == "B" else {**INTENT_NODE, "refund": "collect_details"}
        destinations = [*dict.fromkeys(intent_nodes.values()), END]
        graph.add_conditional_edges("classify_intent", make_router(intent_nodes), destinations)
        # These nodes have their own exits (conditional edges below), the others end the turn.
        own_exits = {"order_agent", "collect_details"}
        for node in destinations[:-1]:
            if node not in own_exits:
                graph.add_edge(node, END)
        if phase == "C":
            from supportops.graph.nodes.refund import (
                approval_gate,
                collect_details,
                execute_refund,
                notify_outcome,
                refund_policy,
                route_after_details,
                route_after_gate,
                route_after_policy,
            )

            graph.add_node("collect_details", collect_details)
            graph.add_node("refund_policy", refund_policy)
            graph.add_node("approval_gate", approval_gate)
            graph.add_conditional_edges(
                "collect_details", route_after_details, ["refund_policy", END]
            )
            graph.add_conditional_edges("refund_policy", route_after_policy, ["approval_gate", END])
            graph.add_node("execute_mock_refund", execute_refund)
            graph.add_node("notify_outcome", notify_outcome)
            graph.add_conditional_edges(
                "approval_gate", route_after_gate, ["execute_mock_refund", "notify_outcome"]
            )
            graph.add_edge("execute_mock_refund", "notify_outcome")
            graph.add_edge("notify_outcome", END)
        return graph
    raise NotImplementedError(f"graph phase {phase} is not built yet")


# Intent -> node name. Entries are added as the nodes land.
INTENT_NODE = {
    "question": "rag_answer",
    "other": "fixed_reply",
    "complaint": "escalate",
    "human": "escalate",
    "refund": "refund_fallback",
    "order": "order_agent",
}


def make_router(intent_nodes: dict[str, str]) -> Callable[[ConversationState], str]:
    """The router for one phase's intent table. A failed classifier ends the turn."""

    def route_after_classify(state: ConversationState) -> str:
        if state.get("reply") is not None:
            # The classifier already ended the turn: it failed (`error`), or the call cap spoke.
            return END
        return intent_nodes[state.get("intent") or "other"]

    return route_after_classify
