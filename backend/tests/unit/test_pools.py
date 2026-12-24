"""Model pools from settings: order, caps with headroom, and the next-UTC-day wait
(spec 04, R26, R30)."""

import logging
from datetime import UTC, datetime

import pytest
from pydantic import SecretStr

from support.settings import make_settings
from supportops.llm.budget import seconds_until_next_utc_day
from supportops.llm.pools import Pool, answer_pools, max_call_tokens

GROQ_MODELS = ["openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"]


def test_default_pools_are_the_groq_models_in_order_then_gemini() -> None:
    settings = make_settings(groq_api_key=SecretStr("g"), google_api_key=SecretStr("k"))

    pools = answer_pools(settings)

    assert pools == [
        *(
            Pool(provider="groq", model=model, daily_token_cap=160000, daily_request_cap=80)
            for model in GROQ_MODELS
        ),
        Pool(
            provider="google",
            model="gemini-3.5-flash-lite",
            daily_token_cap=1000000,
            daily_request_cap=400,
        ),
    ]


def test_pool_keys_name_provider_and_model() -> None:
    pools = answer_pools(make_settings(google_api_key=SecretStr("k")))

    assert [pool.key for pool in pools] == [
        "groq:openai/gpt-oss-120b",
        "groq:qwen/qwen3.8-27b",
        "groq:openai/gpt-oss-20b",
        "google:gemini-3.5-flash-lite",
    ]


def test_headroom_and_limits_come_from_settings() -> None:
    settings = make_settings(
        groq_answer_models="a,b",
        groq_daily_token_limit=1000,
        groq_daily_request_limit=9,
        llm_budget_headroom=0.5,
        gemini_daily_request_limit=7,
        gemini_daily_token_cap=1234,
        google_api_key=SecretStr("k"),
    )

    pools = answer_pools(settings)

    assert [(p.model, p.daily_token_cap, p.daily_request_cap) for p in pools] == [
        ("a", 500, 4),
        ("b", 500, 4),
        ("gemini-3.5-flash-lite", 1234, 3),
    ]


def test_gemini_is_left_out_without_a_google_key(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        pools = answer_pools(make_settings(google_api_key=None))

    assert [pool.provider for pool in pools] == ["groq", "groq", "groq"]


def test_max_call_tokens_is_prompt_plus_answer() -> None:
    assert max_call_tokens(make_settings()) == 3800
    assert (
        max_call_tokens(make_settings(llm_prompt_max_tokens=1000, llm_answer_max_tokens=100))
        == 1100
    )


def test_seconds_until_next_utc_day() -> None:
    assert seconds_until_next_utc_day(datetime(2026, 12, 22, 23, 0, 0, tzinfo=UTC)) == 3600
    assert seconds_until_next_utc_day(datetime(2026, 12, 22, 0, 0, 0, tzinfo=UTC)) == 86400
    assert seconds_until_next_utc_day(datetime(2026, 12, 22, 23, 59, 59, 500_000, tzinfo=UTC)) == 1
