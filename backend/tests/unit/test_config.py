from pathlib import Path

import pytest
from pydantic import ValidationError

from supportops.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[3]
SPIKE_VARS = ("SPIKE_ENABLED", "RERANKER_ENABLED", "MODELS_DIR", "ONNX_THREADS")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (*SPIKE_VARS, "GIT_SHA"):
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
    """Settings with only APP_ENV and CORS_ORIGINS set, ignoring .env and the process env."""
    values: dict[str, object] = {"app_env": app_env}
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
