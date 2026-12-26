"""Wire the nodes into a graph, one phase at a time (spec 06).

Only the runner compiles the result, with the checkpointer. LangGraph is imported inside the
function so importing this module stays cheap.
"""

from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from langgraph.graph import StateGraph

    from supportops.graph.context import TurnContext
    from supportops.graph.state import ConversationState


def build_graph(
    phase: Literal["A", "B", "C"] = "C",
) -> "StateGraph[ConversationState, TurnContext, ConversationState, ConversationState]":
    """The uncompiled graph for a build phase.

    Phase A is the M3 answer alone: `START → rag_answer → END`.
    """
    from langgraph.graph import END, START, StateGraph

    from supportops.graph.context import TurnContext
    from supportops.graph.nodes.rag import rag_answer
    from supportops.graph.state import ConversationState

    graph = StateGraph(ConversationState, context_schema=TurnContext)
    graph.add_node("rag_answer", rag_answer)
    if phase == "A":
        graph.add_edge(START, "rag_answer")
        graph.add_edge("rag_answer", END)
        return graph
    raise NotImplementedError(f"graph phase {phase} is not built yet")
