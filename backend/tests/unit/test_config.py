import logging
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from support.settings import TEST_IP_HASH_SECRET, TEST_JWT_SECRET
from supportops.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[3]
SPIKE_VARS = ("SPIKE_ENABLED", "RERANKER_ENABLED", "MODELS_DIR", "ONNX_THREADS")
M1_VARS = (
    "APP_ENV",
    "APP_DATABASE_URL",
    "TEST_APP_DATABASE_URL",
    "TEST_SUPERUSER_DATABASE_URL",
    "JWT_SECRET",
    "IP_HASH_SECRET",
    "SESSION_TTL_HOURS",
    "DEMO_CUSTOMERS_PER_HOUR",
    "TRUSTED_PROXY_COUNT",
    "CLEANUP_INTERVAL_MINUTES",
    "SEED_ADMIN_PASSWORD",
)
M2_VARS = (
    "MAX_UPLOAD_BYTES",
    "WORKER_IN_PROCESS",
    "WORKER_POLL_SECONDS",
    "JOB_LEASE_SECONDS",
    "JOB_MAX_ATTEMPTS",
    "JOB_BACKOFF_BASE_SECONDS",
    "MAX_PDF_PAGES",
    "MAX_CHUNKS_PER_DOCUMENT",
    "CHUNK_SIZE_CHARS",
    "CHUNK_OVERLAP_CHARS",
)
SECRETS = {"jwt_secret": TEST_JWT_SECRET, "ip_hash_secret": TEST_IP_HASH_SECRET}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (*SPIKE_VARS, *M1_VARS, *M2_VARS, "GIT_SHA"):
        monkeypatch.delenv(name, raising=False)


def test_spike_settings_defaults() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.spike_enabled is False
    assert settings.reranker_enabled is True
    assert settings.onnx_threads == 4
    assert settings.models_dir == Path(".models")
    assert settings.git_sha is None


def test_spike_settings_parse_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SPIKE_ENABLED", "true")
    monkeypatch.setenv("RERANKER_ENABLED", "false")
    monkeypatch.setenv("MODELS_DIR", "/app/.models")
    monkeypatch.setenv("ONNX_THREADS", "1")
    monkeypatch.setenv("GIT_SHA", "abc123")

    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.spike_enabled is True
    assert settings.reranker_enabled is False
    assert settings.models_dir == Path("/app/.models")
    assert settings.onnx_threads == 1
    assert settings.git_sha == "abc123"


def test_onnx_threads_zero_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ONNX_THREADS", "0")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def cors_settings(app_env: str, cors_origins: list[str] | None = None) -> Settings:
    """Settings with only APP_ENV, the secrets and CORS_ORIGINS set, ignoring .env."""
    values: dict[str, object] = {"app_env": app_env, **SECRETS}
    if cors_origins is not None:
        values["cors_origins"] = cors_origins
    return Settings(_env_file=None, **values)  # type: ignore[call-arg, arg-type]


@pytest.fixture
def no_cors_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("APP_ENV", "CORS_ORIGINS"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.usefixtures("no_cors_env")
def test_cors_defaults_to_vite_dev_server_in_development() -> None:
    assert cors_settings("development").cors_origins == ["http://localhost:5173"]


@pytest.mark.usefixtures("no_cors_env")
def test_cors_defaults_to_no_origin_outside_development() -> None:
    assert cors_settings("production").cors_origins == []


@pytest.mark.usefixtures("no_cors_env")
@pytest.mark.parametrize(
    "origin", ["http://localhost:5173", "http://127.0.0.1:8080", "https://localhost"]
)
def test_localhost_cors_origin_is_rejected_in_production(origin: str) -> None:
    """SR3: a credentialed localhost origin must not be deployable."""
    with pytest.raises(ValidationError, match="only allowed in development"):
        cors_settings("production", [origin])


@pytest.mark.usefixtures("no_cors_env")
def test_real_cors_origin_is_allowed_in_production() -> None:
    settings = cors_settings("production", ["https://supportops.pages.dev"])

    assert settings.cors_origins == ["https://supportops.pages.dev"]


@pytest.mark.parametrize("name", SPIKE_VARS)
def test_spike_variable_documented_in_env_example(name: str) -> None:
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")

    assert f"\n{name}=" in text


# ---------- M1 settings (spec 02: R15, R23, R30, R32, R33, R39, R40) ----------


def bare_settings(**values: Any) -> Settings:
    """Settings from the arguments only; clean_env has removed the process variables."""
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_m1_settings_defaults() -> None:
    settings = bare_settings()

    assert settings.app_database_url is None
    assert settings.test_app_database_url is None
    assert settings.test_superuser_database_url is None
    assert settings.session_ttl_hours == 24
    assert settings.demo_customers_per_hour == 5
    assert settings.trusted_proxy_count == 0
    assert settings.cleanup_interval_minutes == 360
    assert settings.seed_admin_password is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("session_ttl_hours", 0),
        ("demo_customers_per_hour", 0),
        ("trusted_proxy_count", -1),
        ("cleanup_interval_minutes", 9),  # Neon sleeps after 5 idle minutes
    ],
)
def test_m1_settings_reject_values_below_the_minimum(field: str, value: int) -> None:
    with pytest.raises(ValidationError, match=field):
        bare_settings(**{field: value})


def test_blank_urls_and_password_mean_not_set(monkeypatch: pytest.MonkeyPatch) -> None:
    names = (
        "APP_DATABASE_URL",
        "TEST_APP_DATABASE_URL",
        "TEST_SUPERUSER_DATABASE_URL",
        "SEED_ADMIN_PASSWORD",
    )
    for name in names:
        monkeypatch.setenv(name, "")

    settings = bare_settings()

    assert [getattr(settings, name.lower()) for name in names] == [None] * len(names)


# AC30
@pytest.mark.parametrize("app_env", ["production", "test", "staging"])
@pytest.mark.parametrize("field", ["jwt_secret", "ip_hash_secret"])
@pytest.mark.parametrize("value", [None, "", "short-but-recognisable", "x" * 31])
def test_bad_secret_outside_development_is_refused_without_printing_it(
    app_env: str, field: str, value: str | None
) -> None:
    with pytest.raises(ValidationError) as caught:
        bare_settings(app_env=app_env, **{**SECRETS, field: value})

    message = str(caught.value)
    assert f"{field.upper()} must be at least 32 bytes" in message
    if value:
        assert value not in message
    for secret in SECRETS.values():
        assert secret not in message


# AC30
def test_secret_length_is_counted_in_bytes() -> None:
    settings = bare_settings(app_env="production", **{**SECRETS, "jwt_secret": "é" * 16})

    assert settings.jwt_secret is not None


# AC30 (a different field failing must not print the secrets either)
def test_unrelated_validation_error_does_not_print_secrets() -> None:
    with pytest.raises(ValidationError) as caught:
        bare_settings(app_env="production", **SECRETS, cors_origins=["http://localhost:5173"])

    for secret in SECRETS.values():
        assert secret not in str(caught.value)


# AC30
def test_development_replaces_missing_secrets_and_warns(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="supportops.config"):
        first, second = bare_settings(), bare_settings()

    assert first.jwt_secret is not None and first.ip_hash_secret is not None
    assert second.jwt_secret is not None
    assert len(first.jwt_secret.get_secret_value().encode()) >= 32
    assert first.jwt_secret != first.ip_hash_secret
    assert first.jwt_secret != second.jwt_secret, "random for each process, not a constant"
    for name in ("JWT_SECRET", "IP_HASH_SECRET"):
        assert name in caplog.text
    assert first.jwt_secret.get_secret_value() not in caplog.text


def test_development_keeps_configured_secrets_without_a_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings = bare_settings(**SECRETS)

    assert settings.jwt_secret is not None
    assert settings.jwt_secret.get_secret_value() == TEST_JWT_SECRET
    assert "SECRET" not in caplog.text


@pytest.mark.parametrize(
    "field",
    [
        "database_url",
        "app_database_url",
        "test_database_url",
        "test_app_database_url",
        "test_superuser_database_url",
    ],
)
def test_database_urls_are_hidden_from_reprs(field: str) -> None:
    """pytest and logs print reprs, and a database URL holds a password."""
    url = "postgresql+psycopg://user:pw-canary@db.example/app"
    settings = bare_settings(**{field: url})

    assert getattr(settings, field).get_secret_value() == url
    assert "pw-canary" not in repr(settings)
    assert "pw-canary" not in str(settings)


# ---------- M2 settings (spec 03: R9, R13, R19, R20, R22, R23, R26, R27, R38) ----------


def test_m2_settings_defaults() -> None:
    settings = bare_settings()

    assert settings.max_upload_bytes == 2 * 1024 * 1024
    assert settings.job_lease_seconds == 300
    assert settings.job_max_attempts == 3
    assert settings.job_backoff_base_seconds == 30
    assert settings.max_pdf_pages == 200
    assert settings.max_chunks_per_document == 500
    assert settings.chunk_size_chars == 1000
    assert settings.chunk_overlap_chars == 150


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_upload_bytes", 0),
        ("worker_poll_seconds", 0),
        ("job_lease_seconds", 29),
        ("job_max_attempts", 0),
        ("job_backoff_base_seconds", -1),
        ("max_pdf_pages", 0),
        ("max_chunks_per_document", 0),
        ("chunk_size_chars", 199),
        ("chunk_size_chars", 1501),  # above this a chunk could pass bge-small's 512 tokens
        ("chunk_overlap_chars", -1),
    ],
)
def test_m2_settings_reject_values_out_of_bounds(field: str, value: int) -> None:
    with pytest.raises(ValidationError, match=field):
        bare_settings(**{field: value})


@pytest.mark.parametrize(("size", "overlap"), [(1000, 1000), (500, 600)])
def test_chunk_overlap_must_be_smaller_than_chunk_size(size: int, overlap: int) -> None:
    with pytest.raises(ValidationError, match="CHUNK_OVERLAP_CHARS"):
        bare_settings(chunk_size_chars=size, chunk_overlap_chars=overlap)


def test_chunk_bounds_are_accepted() -> None:
    settings = bare_settings(chunk_size_chars=200, chunk_overlap_chars=199)

    assert (settings.chunk_size_chars, settings.chunk_overlap_chars) == (200, 199)


def test_worker_defaults_in_development() -> None:
    settings = bare_settings(app_env="development")

    assert settings.worker_in_process is False
    assert settings.worker_poll_seconds == 5


@pytest.mark.parametrize("app_env", ["production", "test"])
def test_worker_defaults_outside_development(app_env: str) -> None:
    """R23: a forgotten env var on a host must not poll Neon every 5 s."""
    settings = bare_settings(app_env=app_env, **SECRETS)

    assert settings.worker_in_process is True
    assert settings.worker_poll_seconds == 600


@pytest.mark.parametrize("app_env", ["development", "production"])
def test_explicit_worker_settings_win(app_env: str) -> None:
    flipped = app_env == "development"
    settings = bare_settings(
        app_env=app_env, worker_in_process=flipped, worker_poll_seconds=42, **SECRETS
    )

    assert settings.worker_in_process is flipped
    assert settings.worker_poll_seconds == 42


def test_worker_settings_parse_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WORKER_IN_PROCESS", "true")
    monkeypatch.setenv("WORKER_POLL_SECONDS", "7")

    settings = bare_settings()

    assert settings.worker_in_process is True
    assert settings.worker_poll_seconds == 7


def test_blank_worker_settings_mean_not_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """.env.example leaves both blank, so a copied .env must still start."""
    monkeypatch.setenv("WORKER_IN_PROCESS", "")
    monkeypatch.setenv("WORKER_POLL_SECONDS", "")

    settings = bare_settings()

    assert (settings.worker_in_process, settings.worker_poll_seconds) == (False, 5)


@pytest.mark.parametrize("name", M2_VARS)
def test_m2_variable_documented_in_env_example(name: str) -> None:
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")

    assert f"\n{name}=" in text


def test_env_example_recommends_a_long_poll_in_production() -> None:
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")

    assert "600" in text.split("WORKER_POLL_SECONDS=")[0].rsplit("\n\n", 1)[-1]
