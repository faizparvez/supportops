"""`python -m supportops.jobs [--drain]`: run the ingestion worker outside the API (R13, R14).

Without --drain it polls until Ctrl+C. With --drain it processes every claimable job and exits,
which is how to index documents locally without keeping Neon awake.
"""

import argparse
import asyncio
import logging
import sys
from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.config import Settings, get_settings
from supportops.db.engine import open_database
from supportops.eventloop import selector_loop
from supportops.jobs.worker import Worker

logger = logging.getLogger("supportops.jobs")

WorkerFactory = Callable[[AsyncEngine], Worker]


async def _run(engine: AsyncEngine, worker: Worker, *, drain: bool) -> None:
    try:
        if drain:
            processed = await worker.drain()
            logger.info("Drained %d job(s)", processed)
        else:
            logger.info("Worker %s polling", worker.worker_id)
            await worker.run_forever()
    finally:
        await engine.dispose()


def main(
    argv: list[str] | None = None,
    settings: Settings | None = None,
    *,
    worker_factory: WorkerFactory | None = None,
) -> int:
    """Start the worker on the app role's engine; refuse to start without it."""
    parser = argparse.ArgumentParser(prog="python -m supportops.jobs")
    parser.add_argument(
        "--drain", action="store_true", help="process every claimable job, then exit"
    )
    args = parser.parse_args(argv)
    settings = settings or get_settings()

    # Checked before anything connects. The owner role bypasses RLS, so it is never a fallback.
    if settings.app_database_url is None:
        print(
            "The worker needs APP_DATABASE_URL (the app role); it never uses DATABASE_URL.",
            file=sys.stderr,
        )
        return 1
    engine = open_database(settings).engine
    if engine is None:
        print("APP_DATABASE_URL can't be used; see the log above.", file=sys.stderr)
        return 1

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    worker = (worker_factory or (lambda e: Worker(e, settings)))(engine)
    try:
        # psycopg's async mode needs a selector loop on Windows.
        asyncio.run(_run(engine, worker, drain=args.drain), loop_factory=selector_loop)
    except KeyboardInterrupt:
        logger.info("Stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
