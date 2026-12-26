"""The answer models' parameters, with test keys and no network (spec 04, AC15, R19-R21)."""

import re
from pathlib import Path
from typing import Any, Literal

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


# ---------- Spec 06: the order agent's chain (R7, R12, R13, AC9) ----------


def tool_names(bound_kwargs: dict[str, object]) -> set[str]:
    """Names of the tools bound to a model, whatever the provider's tool format."""
    names: set[str] = set()
    for tool in bound_kwargs["tools"]:  # type: ignore[attr-defined]
        if isinstance(tool, dict) and "function" in tool:
            names.add(tool["function"]["name"])
        elif isinstance(tool, dict):  # Gemini: {"function_declarations": [{"name": ...}]}
            names.update(item["name"] for item in tool["function_declarations"])
        else:
            raise AssertionError(f"unexpected tool format: {tool!r}")
    return names


def test_the_order_agent_uses_the_full_chain_with_its_cap_and_two_tools() -> None:
    from langchain_core.runnables import RunnableBinding, RunnableWithFallbacks

    from supportops.llm.factory import get_model

    chain = get_model("order_agent", settings())

    assert isinstance(chain, RunnableWithFallbacks)
    wrappers = [chain.runnable, *chain.fallbacks]
    assert [w.pool.model for w in wrappers] == [*GROQ_MODELS, "gemini-3.5-flash-lite"]  # type: ignore[attr-defined]
    for wrapper in wrappers:
        binding = wrapper.model  # type: ignore[attr-defined]
        assert isinstance(binding, RunnableBinding)
        assert tool_names(binding.kwargs) == {"lookup_order", "list_orders"}
        # Tools and structured output never share a chain (design: no chain uses both).
        assert "response_format" not in binding.kwargs
        assert "ls_structured_output_format" not in binding.kwargs
    groq = [w.model.bound for w in wrappers[:3]]  # type: ignore[attr-defined]
    assert all(isinstance(model, ChatGroq) and model.max_tokens == 400 for model in groq)
    gemini = wrappers[3].model.bound  # type: ignore[attr-defined]
    assert isinstance(gemini, ChatGoogleGenerativeAI) and gemini.max_output_tokens == 400


def test_the_answer_chain_is_unchanged_by_the_new_roles() -> None:
    from langchain_core.runnables import RunnableBinding

    from supportops.llm.factory import get_model

    chain = get_model("answer", settings(llm_answer_max_tokens=700))

    for wrapper in [chain.runnable, *chain.fallbacks]:
        assert not isinstance(wrapper.model, RunnableBinding)  # type: ignore[attr-defined]
    assert chain.runnable.model.max_tokens == 700  # type: ignore[attr-defined]


def test_the_role_caps_are_the_answer_setting_and_the_agent_constant() -> None:
    from supportops.llm.factory import ROLE_MAX_OUTPUT, role_max_output

    assert ROLE_MAX_OUTPUT["order_agent"] == 400
    assert role_max_output("order_agent", settings()) == 400
    assert role_max_output("answer", settings(llm_answer_max_tokens=650)) == 650


def test_the_tool_argument_models_hold_business_arguments_only() -> None:
    from supportops.graph.tools import (
        INJECTED_KEYS,
        NOT_FOUND,
        CustomerScope,
        ListOrdersArgs,
        LookupOrderArgs,
    )

    assert set(LookupOrderArgs.model_fields) == {"order_number"}
    assert set(ListOrdersArgs.model_fields) == {"status", "limit"}
    assert not INJECTED_KEYS & (
        set(LookupOrderArgs.model_fields) | set(ListOrdersArgs.model_fields)
    )
    assert {"tenant_id", "customer_id"} == INJECTED_KEYS
    assert NOT_FOUND == "I couldn't find an order with that number on your account."
    assert set(CustomerScope.__dataclass_fields__) == INJECTED_KEYS  # type: ignore[attr-defined]
    with pytest.raises(ValueError):
        ListOrdersArgs(limit=11)
    with pytest.raises(ValueError):
        LookupOrderArgs(order_number="x" * 33)
    assert ListOrdersArgs().limit == 5


def test_chat_services_gain_chains_that_default_to_none() -> None:
    from supportops.chat.services import ChatServices

    services = ChatServices(models=object(), answer_chain=lambda: None, pools=list)  # type: ignore[arg-type,return-value]

    assert services.agent_chain is None
    assert services.classifier_chain is None
    assert services.details_chain is None


def test_the_structured_role_caps_cover_a_long_echoed_reason() -> None:
    """collect_details repeats the customer's reason, so a 700-character one must still fit."""
    import json

    from supportops.chat.prompt import estimate_tokens
    from supportops.graph.nodes.refund import RefundDetails
    from supportops.llm.factory import ROLE_MAX_OUTPUT, role_max_output

    reason = "The sneakers arrived too small and the sole came loose. " * 13
    details = RefundDetails(order_number="VO-10023", reason=reason[:700])
    echoed = estimate_tokens(json.dumps(details.model_dump()))
    reasoning_headroom = 150  # measured 42 tokens in total on a short sample, so 150 is generous

    assert len(details.reason or "") == 700
    assert echoed + reasoning_headroom <= ROLE_MAX_OUTPUT["collect_details"]
    assert ROLE_MAX_OUTPUT["classifier"] == 300
    assert role_max_output("collect_details", settings()) == 600


def structured_binding(wrapper: Any) -> Any:
    """The model with its schema bound. `with_structured_output(include_raw=True)` builds
    `{raw: bound_model} | parser`, so the bound model sits in the first step's `raw` branch."""
    return wrapper.model.first.steps__["raw"]


@pytest.mark.parametrize(
    ("role", "schema"),
    [("classifier", "IntentResult"), ("collect_details", "RefundDetails")],
)
def test_the_structured_roles_start_at_the_small_model_and_fall_through_to_gemini(
    role: Literal["classifier", "collect_details"], schema: str
) -> None:
    from supportops.llm.factory import ROLE_MAX_OUTPUT, get_model

    chain = get_model(role, settings())
    wrappers = [chain.runnable, *chain.fallbacks]

    assert [w.pool.model for w in wrappers] == ["openai/gpt-oss-20b", "gemini-3.5-flash-lite"]
    assert [w.position for w in wrappers] == [0, 1]
    for wrapper in wrappers:
        binding = structured_binding(wrapper)
        # LangChain records the structured-output request the same way for every provider.
        fmt = binding.kwargs["ls_structured_output_format"]
        assert fmt["kwargs"] == {"method": "json_schema"}
        assert fmt["schema"]["title"] == schema
        assert "tools" not in binding.kwargs  # structured output and tools never share a chain
        model = binding.bound
        cap = getattr(model, "max_tokens", None) or model.max_output_tokens
        assert cap == ROLE_MAX_OUTPUT[role]


def test_the_structured_chain_keeps_the_raw_message_for_usage_and_finish_reason() -> None:
    from supportops.llm.factory import get_model

    chain = get_model("classifier", settings())
    parser = chain.runnable.model.last  # type: ignore[attr-defined]

    # include_raw=True: the parser step ADDS `parsed` and `parsing_error` next to `raw`
    # (RunnableAssign), which is what BudgetedModel reads usage and finish_reason from.
    assert "parsed" in parser.runnable.mapper.steps__  # type: ignore[attr-defined]
    assert set(chain.runnable.model.first.steps__) == {"raw"}  # type: ignore[attr-defined]


def test_an_unknown_start_at_is_refused_for_the_structured_roles() -> None:
    from supportops.llm.factory import get_model

    with pytest.raises(ValueError):
        get_model("classifier", settings(), start_at="no/such-model")
