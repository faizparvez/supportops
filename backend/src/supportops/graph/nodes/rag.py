"""`rag_answer`: the M3 grounded answer as a graph node (spec 06, R3, R4).

The answer logic itself did not move: this node reads history from graph state, calls
`answer_from_documents`, forwards its events to the client and records the reply in state.
"""

from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.runtime import Runtime

from supportops.chat.events import DoneEvent
from supportops.chat.handler import TurnRequest, TurnResult, answer_from_documents
from supportops.chat.prompt import history_from_messages
from supportops.graph.context import TurnContext
from supportops.graph.state import ConversationState, Reply, history_window


async def rag_answer(state: ConversationState, runtime: Runtime[TurnContext]) -> dict[str, Any]:
    """Answer the newest customer message from the tenant's documents.

    The runner already saved the question and put it last in `messages`, so history is
    everything before it. `DoneEvent` is not forwarded: the runner builds it from `reply`,
    because only it knows whether a later node (an approval) also ran.
    """
    context = runtime.context
    if context.principal is None:
        raise RuntimeError("rag_answer needs the customer's principal")
    messages = state["messages"]
    last_human = max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage))
    history = history_from_messages(
        history_window(messages[:last_human], context.settings.chat_history_messages)
    )
    request = TurnRequest(
        conversation=context.conversation,
        principal=context.principal,
        content=str(messages[last_human].content),
        started=context.started,
        tenant_name=context.tenant_name,
        tenant_settings=context.tenant_settings,
    )
    result = TurnResult()
    async for event in answer_from_documents(
        request,
        history,
        engine=context.engine,
        settings=context.settings,
        services=context.services,
        clock=context.clock,
        result=result,
    ):
        if not isinstance(event, DoneEvent):
            runtime.stream_writer(event)
    if result.failed or result.message_id is None:
        reply = Reply(message_id="", abstained=False, reason=None, failed=True)
        return {"reply": reply, "human_offered": False}
    reply = Reply(
        message_id=str(result.message_id),
        abstained=result.abstained,
        reason=result.reason,
        failed=False,
    )
    return {
        # Same id as the messages row, so state and the display copy never disagree.
        "messages": [AIMessage(id=str(result.message_id), content=result.text)],
        "human_offered": result.human_offered,
        "reply": reply,
    }
