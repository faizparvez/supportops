"""The answer models' parameters, with test keys and no network (spec 04, AC15, R19-R21)."""

import re
from pathlib import Path

import pytest
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from pydantic import SecretStr

from support.settings import make_settings
from supportops.config import Settings
from supportops.llm.factory import build_answer_models

ROOT = Path(__file__).resolve().parents[3]
GROQ_MODELS = ["openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"]


def settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "groq_api_key": SecretStr("test-groq-key"),
        "google_api_key": SecretStr("test-google-key"),
    }
    values.update(overrides)
    return make_settings(**values)


def test_slots_are_the_groq_models_in_order_then_gemini() -> None:
    slots = build_answer_models(settings())

    assert [pool.model for pool, _ in slots] == [*GROQ_MODELS, "gemini-3.5-flash-lite"]
    assert all(isinstance(model, ChatGroq) for _, model in slots[:3])
    assert isinstance(slots[3][1], ChatGoogleGenerativeAI)
    assert [model.model_name for _, model in slots[:3]] == GROQ_MODELS  # type: ignore[attr-defined]


def test_every_groq_model_has_no_retries_and_the_configured_limits() -> None:
    s = settings(llm_answer_temperature=0.4, llm_request_timeout_seconds=12.5)

    for _, model in build_answer_models(s)[:3]:
        assert isinstance(model, ChatGroq)
        assert model.max_retries == 0
        assert model.max_tokens == 800
        assert model.temperature == 0.4
        assert model.request_timeout == 12.5


def test_gpt_oss_hides_reasoning_without_reasoning_format() -> None:
    for _, model in build_answer_models(settings()):
        if isinstance(model, ChatGroq) and model.model_name.startswith("openai/gpt-oss"):
            assert model.reasoning_effort == "low"
            assert model.model_kwargs == {"include_reasoning": False}
            assert model.reasoning_format is None


def test_qwen_hides_reasoning_with_reasoning_format() -> None:
    qwen = next(
        model
        for _, model in build_answer_models(settings())
        if isinstance(model, ChatGroq) and model.model_name == "qwen/qwen3.8-27b"
    )

    assert qwen.reasoning_format == "hidden"
    assert qwen.reasoning_effort == "low"
    assert "include_reasoning" not in qwen.model_kwargs


def test_gemini_has_the_configured_id_no_retries_and_minimal_thinking() -> None:
    _, gemini = build_answer_models(settings(llm_request_timeout_seconds=12.5))[-1]

    assert isinstance(gemini, ChatGoogleGenerativeAI)
    assert gemini.model == "gemini-3.5-flash-lite"
    assert gemini.max_retries == 0
    assert gemini.reasoning_effort == "minimal"
    assert gemini.max_output_tokens == 800
    assert gemini.timeout == 12.5


def test_gemini_is_left_out_without_its_key() -> None:
    slots = build_answer_models(settings(google_api_key=None))

    assert [pool.provider for pool, _ in slots] == ["groq", "groq", "groq"]


def test_keys_come_from_settings_not_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "from-environment")
    monkeypatch.setenv("GOOGLE_API_KEY", "from-environment")

    slots = build_answer_models(settings())

    groq, gemini = slots[0][1], slots[-1][1]
    assert isinstance(groq, ChatGroq) and isinstance(gemini, ChatGoogleGenerativeAI)
    assert groq.groq_api_key is not None
    assert groq.groq_api_key.get_secret_value() == "test-groq-key"
    assert gemini.google_api_key is not None
    assert gemini.google_api_key.get_secret_value() == "test-google-key"


def test_no_groq_key_builds_nothing() -> None:
    with pytest.raises(RuntimeError, match="GROQ_API_KEY"):
        build_answer_models(settings(groq_api_key=None))


def test_the_langchain_umbrella_package_is_not_locked() -> None:
    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")

    assert re.search(r'^name = "langchain"$', lock, re.MULTILINE) is None


# AC15 (the chain's shape: each BudgetedModel holds its vendor model, Q1 decided)
def test_the_chain_is_budgeted_models_with_fallbacks_in_order() -> None:
    from langchain_core.runnables import RunnableWithFallbacks

    from supportops.llm.budgeted import BudgetedModel
    from supportops.llm.factory import get_model

    chain = get_model("answer", settings())

    assert isinstance(chain, RunnableWithFallbacks)
    wrappers = [chain.runnable, *chain.fallbacks]
    assert all(isinstance(w, BudgetedModel) for w in wrappers)
    assert [w.position for w in wrappers] == [0, 1, 2, 3]  # type: ignore[attr-defined]
    for wrapper, name in zip(wrappers[:3], GROQ_MODELS, strict=True):
        assert isinstance(wrapper.model, ChatGroq)  # type: ignore[attr-defined]
        assert wrapper.model.model_name == name  # type: ignore[attr-defined]
        assert wrapper.model.max_retries == 0  # type: ignore[attr-defined]
        assert wrapper.model.max_tokens == 800  # type: ignore[attr-defined]
    assert isinstance(wrappers[3].model, ChatGoogleGenerativeAI)  # type: ignore[attr-defined]
    assert wrappers[3].model.model == "gemini-3.5-flash-lite"  # type: ignore[attr-defined]


def test_start_at_drops_the_earlier_models() -> None:
    from supportops.llm.factory import get_model

    chain = get_model("answer", settings(), start_at="qwen/qwen3.8-27b")

    wrappers = [chain.runnable, *chain.fallbacks]
    assert [w.pool.model for w in wrappers] == [  # type: ignore[attr-defined]
        "qwen/qwen3.8-27b",
        "openai/gpt-oss-20b",
        "gemini-3.5-flash-lite",
    ]
    assert wrappers[0].position == 0  # type: ignore[attr-defined]


def test_start_at_must_be_in_the_chain() -> None:
    from supportops.llm.factory import get_model

    with pytest.raises(ValueError, match="not in the answer chain"):
        get_model("answer", settings(), start_at="no-such-model")
