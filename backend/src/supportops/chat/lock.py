"""One turn at a time per conversation: a Postgres session advisory lock (spec 06, R26).

A customer's second message, or an admin's decision, must not run while a turn of the same
conversation is still running: both would write to the same graph thread. The lock lives on its
own connection from a separate engine (`NullPool`), never on the app's pooled connections:
closing that connection always ends its session, and Postgres then frees the lock. A pooled
connection would go back to the pool still holding it.
"""

import asyncio
import logging
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from supportops.config import Settings
from supportops.db.engine import CONNECT_ARGS

logger = logging.getLogger(__name__)

# Longer than any turn (4 model calls of up to 30 s each, plus retrieval). If a lock connection
# is leaked, Postgres ends its idle session after this long and the lock is free again.
LOCK_IDLE_SESSION_TIMEOUT = "10min"

_KEY = "hashtextextended('conversation:' || :id, 0)"


def build_lock_engine(settings: Settings) -> AsyncEngine | None:
    """The engine that opens lock connections, or None when there is no usable app database.

    It uses the app role (so no tenant data is reachable beyond what RLS allows) and no pool:
    each lock is a connection opened on acquire and closed on release. AUTOCOMMIT means the
    lock connection never sits inside a transaction. Opens no connection itself.
    """
    if settings.app_database_url is None:
        return None
    try:
        return create_async_engine(
            settings.app_database_url.get_secret_value(),
            poolclass=NullPool,
            isolation_level="AUTOCOMMIT",
            hide_parameters=True,
            connect_args=CONNECT_ARGS,
        )
    except Exception as exc:
        # Class name only: SQLAlchemy puts the URL it couldn't parse in the message. Like
        # `open_database`, a bad URL must not stop the app from starting (`/health` reports it).
        logger.error(
            "APP_DATABASE_URL can't be used for conversation locks: %s", type(exc).__name__
        )
        return None


class ConversationLock:
    """A held lock. Call `release()` when the turn ends; calling it twice is harmless."""

    def __init__(self, connection: AsyncConnection, conversation_id: UUID, backend_pid: int):
        self._connection = connection
        self._conversation_id = conversation_id
        self.backend_pid = backend_pid
        self._released = False

    async def release(self) -> None:
        """Unlock and close the connection, even if the caller is being cancelled.

        Shielded, so a cancelled request (a client that went away) cannot leave the lock held.
        If the unlock itself fails, the connection is invalidated: closing it ends the session,
        and Postgres frees the lock with it.
        """
        if self._released:
            return
        self._released = True
        await asyncio.shield(self._release())

    async def _release(self) -> None:
        try:
            await self._connection.execute(
                text(f"SELECT pg_advisory_unlock({_KEY})"), {"id": str(self._conversation_id)}
            )
        except Exception:
            logger.warning("Unlocking a conversation failed; closing its connection instead")
            try:
                await self._connection.invalidate()
            except Exception:
                logger.warning("Invalidating the lock connection failed")
        finally:
            try:
                await self._connection.close()
            except Exception:
                logger.warning("Closing the lock connection failed")


async def try_lock_conversation(
    lock_engine: AsyncEngine, conversation_id: UUID
) -> ConversationLock | None:
    """Take the conversation's lock without waiting: the lock, or None if someone holds it.

    Why not wait: a customer who sends a second message while the first is still answering gets
    an immediate "busy" instead of a queue of stalled requests.
    """
    connection = await lock_engine.connect()
    try:
        await connection.execute(text(f"SET idle_session_timeout = '{LOCK_IDLE_SESSION_TIMEOUT}'"))
        row = (
            await connection.execute(
                text(f"SELECT pg_try_advisory_lock({_KEY}), pg_backend_pid()"),
                {"id": str(conversation_id)},
            )
        ).one()
    except BaseException:
        await asyncio.shield(connection.close())
        raise
    if not row[0]:
        await connection.close()
        return None
    return ConversationLock(connection, conversation_id, int(row[1]))
