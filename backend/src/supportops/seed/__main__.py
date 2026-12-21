"""`python -m supportops.seed`: fill the DATABASE_URL database with the sample data."""

import asyncio
import sys
from datetime import UTC, datetime

from supportops.config import Settings, get_settings
from supportops.db.engine import build_engine
from supportops.eventloop import selector_loop
from supportops.seed.seeder import seed

# Login has no attempt limit yet, so the password itself has to resist guessing (R23).
MIN_PASSWORD_LENGTH = 20


async def _run(database_url: str, admin_password: str, job_max_attempts: int) -> None:
    engine = build_engine(database_url)
    try:
        await seed(
            engine,
            admin_password=admin_password,
            now=datetime.now(UTC),
            job_max_attempts=job_max_attempts,
        )
    finally:
        await engine.dispose()


def main(settings: Settings | None = None) -> int:
    """Check the settings before connecting, so a mistake never leaves half a seed."""
    settings = settings or get_settings()
    if settings.database_url is None:
        print("Seeding needs DATABASE_URL, the owner role's URL.", file=sys.stderr)
        return 1
    secret = settings.seed_admin_password
    password = secret.get_secret_value() if secret else ""
    if len(password) < MIN_PASSWORD_LENGTH:
        print(
            f"Seeding needs SEED_ADMIN_PASSWORD with at least {MIN_PASSWORD_LENGTH} characters.",
            file=sys.stderr,
        )
        return 1
    # psycopg's async mode needs a selector loop on Windows.
    asyncio.run(
        _run(settings.database_url.get_secret_value(), password, settings.job_max_attempts),
        loop_factory=selector_loop,
    )
    print(
        "Seeded the sample tenants. Index their documents with: python -m supportops.jobs --drain"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
