"""`python -m supportops.graph.setup`: create the checkpoint tables on the DATABASE_URL database.

Run it after `alembic upgrade head` (runbook, "Migrations before merge"), and again after any
`langgraph-checkpoint-postgres` upgrade. Safe to rerun.
"""

import asyncio
import sys

from supportops.config import Settings, get_settings
from supportops.eventloop import selector_loop
from supportops.graph.runner import setup_checkpoints


def main(settings: Settings | None = None) -> int:
    """Owner role only: the API's app role cannot create tables, by design."""
    settings = settings or get_settings()
    if settings.database_url is None:
        print("Checkpoint setup needs DATABASE_URL, the owner role's URL.", file=sys.stderr)
        return 1
    # psycopg's async mode needs a selector loop on Windows.
    asyncio.run(
        setup_checkpoints(settings.database_url.get_secret_value()), loop_factory=selector_loop
    )
    print("Checkpoint tables are ready.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
