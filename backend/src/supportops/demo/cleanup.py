"""Delete expired demo users, so the public demo doesn't fill the database (R33, R34)."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.db.repositories.tenants import list_tenant_ids
from supportops.db.repositories.users import delete_expired_demo_users
from supportops.db.session import tenant_session, transaction

logger = logging.getLogger(__name__)


async def purge_expired_demo_users(engine: AsyncEngine, now: datetime) -> int:
    """Delete expired demo users in every tenant and return how many.

    One transaction per tenant: RLS only lets the app role touch the tenant that is set, so this
    needs no extra privileges (R11).
    """
    async with transaction(engine) as session:
        tenant_ids = await list_tenant_ids(session)
    deleted = 0
    failed = 0
    for tenant_id in tenant_ids:
        # One tenant's failure must not stop cleanup for the tenants after it.
        try:
            async with tenant_session(engine, tenant_id) as session:
                deleted += await delete_expired_demo_users(session, tenant_id, now=now)
        except Exception:
            failed += 1
            logger.exception("Demo cleanup failed for tenant %s; continuing", tenant_id)
    if failed:
        # The loop logs the run as failed; the other tenants were still cleaned.
        raise RuntimeError(f"Demo cleanup failed for {failed} tenant(s); deleted {deleted}")
    return deleted


async def cleanup_loop(engine: AsyncEngine, interval: timedelta) -> None:
    """Purge now, then once per interval, until cancelled. A failed run waits for the next one."""
    while True:
        try:
            deleted = await purge_expired_demo_users(engine, datetime.now(UTC))
            logger.info("Demo cleanup: deleted %d expired users", deleted)
        except Exception:  # not CancelledError, which must end the loop at shutdown
            logger.exception("Demo cleanup failed; retrying at the next interval")
        await asyncio.sleep(interval.total_seconds())
