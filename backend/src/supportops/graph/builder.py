"""Wire the nodes into a graph, one phase at a time (spec 06).

Only the runner compiles the result, with the checkpointer. LangGraph is imported inside the
function so importing this module stays cheap.
"""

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
    if phase == "B":
        from supportops.graph.nodes.classify import classify_intent
        from supportops.graph.nodes.escalate import escalate, refund_fallback
        from supportops.graph.nodes.orders import order_agent, order_tools, route_after_agent
        from supportops.graph.nodes.replies import fixed_reply

        graph.add_node("classify_intent", classify_intent)
        graph.add_node("fixed_reply", fixed_reply)
        graph.add_node("escalate", escalate)
        graph.add_node("refund_fallback", refund_fallback)
        graph.add_node("order_agent", order_agent)
        graph.add_node("order_tools", order_tools)
        # The agent and the tools alternate until the agent answers (or the call cap ends it).
        graph.add_conditional_edges("order_agent", route_after_agent, ["order_tools", END])
        graph.add_edge("order_tools", "order_agent")
        graph.add_edge(START, "classify_intent")
        destinations = [*dict.fromkeys(INTENT_NODE.values()), END]
        graph.add_conditional_edges("classify_intent", route_after_classify, destinations)
        for node in destinations[:-1]:
            if node != "order_agent":  # its exits are the conditional edges above
                graph.add_edge(node, END)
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


def route_after_classify(state: ConversationState) -> str:
    """Pick the next node from the classifier's intent. A failed classifier ends the turn."""
    if state.get("reply") is not None:
        # The classifier already ended the turn: it failed (`error`), or the call cap spoke.
        return END
    return INTENT_NODE[state.get("intent") or "other"]
