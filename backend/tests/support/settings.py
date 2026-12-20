"""Settings for tests: production-like rules, fixed secrets, and never the developer's `.env`."""

from typing import Any

from supportops.config import Settings

# Fixed, so tokens and IP hashes are repeatable. Test-only values, at least 32 bytes each.
TEST_JWT_SECRET = "test-only-jwt-secret-0123456789abcdef"  # noqa: S105
TEST_IP_HASH_SECRET = "test-only-ip-hash-secret-0123456789abcdef"  # noqa: S105


def make_settings(**overrides: Any) -> Settings:
    """Build Settings with APP_ENV=test; database URLs come from the env conftest.py prepared."""
    values: dict[str, Any] = {
        "app_env": "test",
        "jwt_secret": TEST_JWT_SECRET,
        "ip_hash_secret": TEST_IP_HASH_SECRET,
        "cors_origins": [],
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]
