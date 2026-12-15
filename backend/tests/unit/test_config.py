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


@pytest.mark.parametrize("name", SPIKE_VARS)
def test_spike_variable_documented_in_env_example(name: str) -> None:
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")

    assert f"\n{name}=" in text
