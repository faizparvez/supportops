"""Graph-runner test setup: a runner on the test checkpoint database, and a `TurnContext` built
from the same fake `ChatServices` the M3 tests use (spec 06, R3, R12).

Only the models are fake. The runner, the pool, the checkpointer, the budget and the database
are real, so these tests exercise the same paths production does.
"""

import time
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import psycopg
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from support.chat import NOW, TENANT_NAME, TENANT_SETTINGS, principal_of
from support.settings import make_settings
from support.tenants import SeededUser
from supportops.chat.ownership import OwnedConversation
from supportops.chat.services import ChatServices
from supportops.config import Settings
from supportops.graph.context import CallCounter, TurnContext
from supportops.graph.runner import GraphRunner, open_graph_runner


def checkpoint_settings(app_database_url: SecretStr, **overrides: Any) -> Settings:
    """Settings whose checkpoint URL is the test database's app role (the one setup granted)."""
    return make_settings(
        app_database_url=app_database_url, checkpoint_database_url=app_database_url, **overrides
    )


def turn_context(
    engine: AsyncEngine,
    settings: Settings,
    services: ChatServices,
    conversation: OwnedConversation,
    user: SeededUser,
) -> TurnContext:
    """What the route builds for a turn: dependencies, the caller, a fresh call counter."""
    return TurnContext(
        conversation=conversation,
        engine=engine,
        settings=settings,
        services=services,
        clock=lambda: NOW,
        principal=principal_of(conversation.tenant_id, user),
        tenant_name=TENANT_NAME,
        tenant_settings=TENANT_SETTINGS,
        started=time.perf_counter(),
        calls=CallCounter(settings.chat_max_llm_calls_per_turn),
    )


@pytest.fixture
async def graph_runner(app_database_url: SecretStr, migrated: None) -> AsyncIterator[GraphRunner]:
    """A runner opened on the test checkpoint tables, closed after the test.

    Per test, because the pool belongs to the event loop it was opened on.
    """
    async with open_graph_runner(checkpoint_settings(app_database_url)) as runner:
        assert runner is not None
        yield runner


CHECKPOINT_TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")


def thread_rows(conn: psycopg.Connection, conversation_id: UUID | str) -> dict[str, int]:
    """Owner-SQL row counts in the three checkpoint tables for one thread."""
    counts: dict[str, int] = {}
    for table in CHECKPOINT_TABLES:
        row = conn.execute(
            f"SELECT count(*) FROM {table} WHERE thread_id = %s",  # noqa: S608 - fixed names
            (str(conversation_id),),
        ).fetchone()
        counts[table] = row[0] if row else 0
    return counts


async def save_thread(runner: GraphRunner, conversation_id: UUID) -> None:
    """Put a row in each checkpoint table for this thread, without running a turn.

    Uses the saver directly (a test helper, so it may): a checkpoint with one channel value
    gives a `checkpoints` row and a blob, and a pending write gives a `checkpoint_writes` row.
    """
    from langgraph.checkpoint.base import empty_checkpoint

    config = {"configurable": {"thread_id": str(conversation_id), "checkpoint_ns": ""}}
    checkpoint = empty_checkpoint()
    checkpoint["channel_values"] = {"messages": ["hello"]}
    saved = await runner.saver.aput(
        config,  # type: ignore[arg-type]
        checkpoint,
        {"source": "input", "step": 0, "parents": {}},
        {"messages": "1"},
    )
    await runner.saver.aput_writes(saved, [("messages", "pending")], task_id="task-1")
