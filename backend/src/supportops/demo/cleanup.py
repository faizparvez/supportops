"""Delete expired demo users and old rate-limit windows, so the public demo doesn't fill the
database (R33, R34; spec 04, R29)."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.db.repositories.tenants import list_tenant_ids
from supportops.db.repositories.users import (
    delete_expired_demo_users,
    expired_demo_conversation_ids,
)
from supportops.db.session import tenant_session, transaction
from supportops.graph.runner import GraphRunner
from supportops.ratelimit.counters import prune

logger = logging.getLogger(__name__)

# The longest counter window is one UTC day; two days keeps yesterday's for anyone looking.
COUNTER_RETENTION = timedelta(days=2)


async def purge_expired_demo_users(
    engine: AsyncEngine, now: datetime, runner: GraphRunner | None
) -> int:
    """Delete expired demo users in every tenant and return how many.

    One transaction per tenant: RLS only lets the app role touch the tenant that is set, so this
    needs no extra privileges (R11). Each tenant's conversation checkpoints go first, then its
    users, in separate transactions: a crash in between leaves the users, so the next run finds
    the same conversations again, and deleting a missing thread is a no-op.

    Without a runner nothing is deleted: the checkpoints hold raw conversation text and are
    outside RLS, so removing the users would orphan them with nothing left to find them by.
    """
    if runner is None:
        logger.warning("Demo cleanup skipped: no checkpoint runner, so threads can't be deleted")
        return 0
    async with transaction(engine) as session:
        tenant_ids = await list_tenant_ids(session)
    deleted = 0
    failed = 0
    for tenant_id in tenant_ids:
        # One tenant's failure must not stop cleanup for the tenants after it.
        try:
            async with tenant_session(engine, tenant_id) as session:
                conversation_ids = await expired_demo_conversation_ids(session, tenant_id, now=now)
            await runner.delete_threads(conversation_ids)
            async with tenant_session(engine, tenant_id) as session:
                deleted += await delete_expired_demo_users(session, tenant_id, now=now)
        except Exception:
            failed += 1
            logger.exception("Demo cleanup failed for tenant %s; continuing", tenant_id)
    if failed:
        # The loop logs the run as failed; the other tenants were still cleaned.
        raise RuntimeError(f"Demo cleanup failed for {failed} tenant(s); deleted {deleted}")
    return deleted


async def run_cleanup(engine: AsyncEngine, now: datetime, runner: GraphRunner | None) -> None:
    """One cleanup run: purge expired demo users, then prune old counter windows.

    Each step has its own try and transaction, so a failure in one doesn't stop the other.
    """
    try:
        deleted = await purge_expired_demo_users(engine, now, runner)
        logger.info("Demo cleanup: deleted %d expired users", deleted)
    except Exception:  # not CancelledError, which must end the loop at shutdown
        logger.exception("Demo cleanup failed; retrying at the next interval")
    try:
        async with transaction(engine) as session:
            pruned = await prune(session, before=now - COUNTER_RETENTION)
        logger.info("Demo cleanup: pruned %d old rate-limit windows", pruned)
    except Exception:
        logger.exception("Pruning rate-limit windows failed; retrying at the next interval")


async def cleanup_loop(
    engine: AsyncEngine, interval: timedelta, runner: GraphRunner | None
) -> None:
    """Clean up now, then once per interval, until cancelled. A failed step waits for the next."""
    while True:
        await run_cleanup(engine, datetime.now(UTC), runner)
        await asyncio.sleep(interval.total_seconds())
