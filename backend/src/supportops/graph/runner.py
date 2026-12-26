"""The graph runner: the only module that touches LangGraph's checkpointer (ADR-0011, AC2).

The checkpoint tables have no tenant_id and sit outside row-level security. Keeping every
import of `langgraph.checkpoint` in this one file, and having its public methods accept only an
`OwnedConversation`, makes the ownership guard impossible to skip. LangGraph is imported inside
the functions so that importing the app stays light (spec 04, R14).
"""

import contextlib
import logging
from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import UUID

from supportops.chat.events import ERROR_MESSAGES, ChatEvent, DoneEvent, ErrorEvent
from supportops.chat.ownership import OwnedConversation
from supportops.config import Settings
from supportops.db.engine import CONNECT_ARGS, to_libpq_url
from supportops.db.repositories.messages import add_message
from supportops.db.session import tenant_session
from supportops.graph.context import TurnContext

if TYPE_CHECKING:
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from langgraph.graph.state import CompiledStateGraph
    from psycopg_pool import AsyncConnectionPool

logger = logging.getLogger(__name__)

APP_ROLE = "supportops_app"
CHECKPOINT_DATA_TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")

# Two connections stay warm for a turn and a resume; four is the most Neon sees from us.
POOL_MIN, POOL_MAX = 2, 4

# Which nodes the compiled graph contains. It changes with each build phase (A, then B, then C).
GRAPH_PHASE: Literal["A", "B", "C"] = "A"


@dataclass(frozen=True)
class TurnInput:
    """What the customer sent this turn."""

    content: str


@dataclass
class GraphRunner:
    """A compiled graph with its checkpointer. Built only by `open_graph_runner`.

    `graph` and `pool` are public so tests can read state and the pool's settings; they are
    attributes, not methods, and take no conversation id.
    """

    graph: "CompiledStateGraph[Any, Any, Any, Any]"
    saver: "AsyncPostgresSaver"
    pool: "AsyncConnectionPool[Any]"

    async def run_turn(
        self, conversation: OwnedConversation, turn: TurnInput, context: TurnContext
    ) -> AsyncGenerator[ChatEvent]:
        """Run one customer message through the graph, yielding the events for the client.

        Saves the question first (its id becomes the HumanMessage id, so a replay can't add it
        twice), streams the graph, and ends with `done` unless a node reported a failure.
        """
        from langchain_core.messages import HumanMessage

        try:
            async with tenant_session(context.engine, conversation.tenant_id) as session:
                saved = await add_message(
                    session,
                    conversation.tenant_id,
                    conversation.id,
                    role="user",
                    content=turn.content,
                )
        except Exception:
            logger.exception("Chat turn failed before the graph ran")
            yield ErrorEvent(code="internal", message=ERROR_MESSAGES["internal"])
            return
        graph_input = {
            "messages": [HumanMessage(id=str(saved.id), content=turn.content)],
            "tenant_id": str(conversation.tenant_id),
            "customer_id": str(conversation.customer_id),
            # Reset every turn: these describe this turn only.
            "agent_messages": [],
            "reply": None,
        }
        reply: dict[str, Any] | None = None
        stream = cast(
            "AsyncGenerator[tuple[str, Any]]",
            self.graph.astream(
                graph_input,
                {"configurable": {"thread_id": str(conversation.id)}},
                context=context,
                stream_mode=["custom", "updates"],
            ),
        )
        try:
            # aclosing: a client disconnect closes this generator, and the graph run beneath it
            # must stop at once so its nodes' shielded cleanup releases the budget (R42).
            async with contextlib.aclosing(stream) as chunks:
                async for mode, chunk in chunks:
                    if mode == "custom":
                        yield chunk
                    elif mode == "updates":
                        for update in chunk.values():
                            if isinstance(update, dict) and update.get("reply"):
                                reply = update["reply"]
        except Exception:
            logger.exception("The graph failed during a turn")
            yield ErrorEvent(code="internal", message=ERROR_MESSAGES["internal"])
            return
        if reply is None or reply["failed"]:
            if reply is None:
                yield ErrorEvent(code="internal", message=ERROR_MESSAGES["internal"])
            return
        yield DoneEvent(
            message_id=UUID(reply["message_id"]),
            abstained=reply["abstained"],
            reason=reply["reason"],
        )

    async def is_finished(self, conversation: OwnedConversation) -> bool:
        """True when the thread has no pending step and no pending interrupt."""
        state = await self.graph.aget_state({"configurable": {"thread_id": str(conversation.id)}})
        return state.next == () and not state.interrupts

    async def delete_threads(self, conversation_ids: Sequence[UUID]) -> None:
        """Delete every checkpoint row of these conversations (all three tables).

        The one method that takes raw ids: demo cleanup reads them from expired demo users.
        A missing thread is a no-op, so a rerun after a crash is safe.
        """
        for conversation_id in conversation_ids:
            await self.saver.adelete_thread(str(conversation_id))


@asynccontextmanager
async def open_graph_runner(settings: Settings) -> AsyncIterator[GraphRunner | None]:
    """Open the checkpoint pool and compile the graph; yield None when no URL is configured.

    The pool opens without waiting, so a cold Neon compute never blocks startup, and
    `check_connection` replaces a connection Neon dropped while the pool was idle.
    """
    if settings.checkpoint_database_url is None:
        yield None
        return
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    from supportops.graph.builder import build_graph

    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        to_libpq_url(settings.checkpoint_database_url.get_secret_value()),
        min_size=POOL_MIN,
        max_size=POOL_MAX,
        # The saver needs autocommit (it manages its own transactions), no prepared statements
        # (Neon's pooler and reconnects), and dict rows (it reads columns by name).
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            **CONNECT_ARGS,
        },
        check=AsyncConnectionPool.check_connection,
        open=False,
    )
    await pool.open(wait=False)
    try:
        saver = AsyncPostgresSaver(pool)
        graph = build_graph(GRAPH_PHASE).compile(checkpointer=saver)
        yield GraphRunner(graph=graph, saver=saver, pool=pool)
    finally:
        await pool.close()


async def setup_checkpoints(owner_url: str, *, truncate: bool = False) -> None:
    """Create the LangGraph tables as the owner role and give the app role only what it needs.

    Why it is not an Alembic migration: the table definitions belong to the library and change
    with its versions, so `saver.setup()` stays the single source of truth for them. It is
    idempotent, so deploys, CI and the test fixture can all run it. `truncate` is for the eval
    reset only.
    """
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg import AsyncConnection
    from psycopg.rows import dict_row

    connect_args: dict[str, Any] = dict(CONNECT_ARGS)
    # The saver's own DDL needs autocommit (CREATE INDEX CONCURRENTLY) and dict rows.
    async with await AsyncConnection.connect(
        to_libpq_url(owner_url),
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
        **connect_args,
    ) as conn:
        await AsyncPostgresSaver(conn).setup()
        tables = ", ".join(CHECKPOINT_DATA_TABLES)
        await conn.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {tables} TO {APP_ROLE}")
        await conn.execute(f"REVOKE ALL ON checkpoint_migrations FROM {APP_ROLE}")
        if truncate:
            await conn.execute(f"TRUNCATE {tables}")
