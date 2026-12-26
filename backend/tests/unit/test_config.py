import json
import logging
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from support.settings import TEST_IP_HASH_SECRET, TEST_JWT_SECRET
from supportops.config import Settings
from supportops.retrieval.embedder import INDEX_MODEL_ID
from supportops.retrieval.reranker import RERANK_MODEL_ID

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
M3_VARS = (
    "RETRIEVAL_CANDIDATES",
    "RETRIEVAL_TOP_K",
    "RRF_K",
    "HNSW_EF_SEARCH",
    "ABSTAIN_MIN_RERANK_SCORE",
    "ABSTAIN_MIN_COSINE",
    "GROQ_API_KEY",
    "GOOGLE_API_KEY",
    "GROQ_ANSWER_MODELS",
    "GEMINI_ANSWER_MODEL",
    "LLM_ANSWER_MAX_TOKENS",
    "LLM_PROMPT_MAX_TOKENS",
    "CHAT_HISTORY_MAX_TOKENS",
    "LLM_ANSWER_TEMPERATURE",
    "LLM_REQUEST_TIMEOUT_SECONDS",
    "GROQ_REASONING_EFFORT",
    "LLM_BUDGET_HEADROOM",
    "GROQ_DAILY_TOKEN_LIMIT",
    "GROQ_DAILY_REQUEST_LIMIT",
    "GROQ_MINUTE_TOKEN_LIMIT",
    "GROQ_MINUTE_REQUEST_LIMIT",
    "GEMINI_DAILY_REQUEST_LIMIT",
    "GEMINI_MINUTE_REQUEST_LIMIT",
    "GEMINI_MINUTE_TOKEN_LIMIT",
    "GEMINI_DAILY_TOKEN_CAP",
    "CHAT_MAX_MESSAGE_CHARS",
    "CHAT_MESSAGES_PER_IP_PER_HOUR",
    "CHAT_MESSAGES_PER_IP_PER_DAY",
    "CHAT_MAX_CONVERSATIONS_PER_CUSTOMER",
    "LOGIN_WINDOW_MINUTES",
    "LOGIN_FAILURES_PER_IP",
    "LOGIN_FAILURES_PER_ACCOUNT",
)
M4_VARS = (
    "CHECKPOINT_DATABASE_URL",
    "CHAT_HISTORY_MESSAGES",
    "CHAT_MAX_LLM_CALLS_PER_TURN",
    "CONVERSATION_POLLS_PER_IP_PER_MINUTE",
)
SECRETS = {"jwt_secret": TEST_JWT_SECRET, "ip_hash_secret": TEST_IP_HASH_SECRET}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (*SPIKE_VARS, *M1_VARS, *M2_VARS, *M3_VARS, *M4_VARS, "GIT_SHA"):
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


# ---------- M3 settings (spec 04: R8-R12, R19, R21, R26, R30, R33, R39, R40, R43, D4) ----------


def test_m3_retrieval_defaults() -> None:
    settings = bare_settings()

    assert settings.retrieval_candidates == 20
    assert settings.retrieval_top_k == 5
    assert settings.rrf_k == 60
    assert settings.hnsw_ef_search == 100
    assert settings.abstain_min_rerank_score == -5.131
    assert settings.abstain_min_cosine == 0.6254


def latest_deterministic_result() -> Path:
    """The newest committed deterministic result; LLM-suite files (*-llm.json) are skipped."""
    results = sorted(
        path
        for path in (REPO_ROOT / "docs" / "eval" / "results").glob("*.json")
        if not path.name.endswith("-llm.json")
    )
    return results[-1]


# AC25 (R33: the defaults sit inside the gap the committed baseline found, for these models)
def test_abstain_defaults_lie_inside_the_committed_baseline_gap() -> None:
    """Any threshold strictly inside the gap makes the same decisions on the golden set. The
    exact midpoint isn't pinned: the cosine edges move by about 0.015 between runs, because the
    HNSW index is approximate."""
    from eval.metrics import SweepRow, threshold_gap

    latest = json.loads(latest_deterministic_result().read_text(encoding="utf-8"))
    settings = bare_settings()

    assert latest["suite"] == "deterministic"
    for scorer, default in (
        ("rerank", settings.abstain_min_rerank_score),
        ("cosine", settings.abstain_min_cosine),
    ):
        threshold = latest["thresholds"][scorer]
        # gap_low: the highest unanswerable top score the threshold can still catch within the
        # 10% false-abstention limit (for cosine, not the hardest unanswerable question: a
        # near-miss scores higher). gap_high: the lowest answerable top score above gap_low.
        low, high = threshold["gap_low"], threshold["gap_high"]
        assert low is None or low < default, f"{scorer}: {default} is not above {low}"
        assert default < high, f"{scorer}: {default} is not below {high}"
        assert threshold["false_rate"] <= 0.10
        assert threshold["scorer"] == scorer
        assert threshold["embedder"] == INDEX_MODEL_ID
        assert threshold["reranker"] == RERANK_MODEL_ID
        rows = [
            SweepRow(row["threshold"], row["recall"], row["false_rate"])
            for row in latest["sweeps"][scorer]
        ]
        gap = threshold_gap(rows)
        assert (gap.low, gap.high, gap.false_rate) == (low, high, threshold["false_rate"])


def test_threshold_references_name_the_latest_deterministic_result() -> None:
    name = latest_deterministic_result().name

    for path in ("backend/src/supportops/config.py", ".env.example", "docs/eval/README.md"):
        assert name in (REPO_ROOT / path).read_text(encoding="utf-8"), path


def test_m3_llm_defaults() -> None:
    settings = bare_settings()

    assert settings.groq_api_key is None
    assert settings.google_api_key is None
    assert settings.groq_answer_models == [
        "openai/gpt-oss-120b",
        "qwen/qwen3.8-27b",
        "openai/gpt-oss-20b",
    ]
    assert settings.gemini_answer_model == "gemini-3.5-flash-lite"
    assert settings.llm_answer_max_tokens == 800
    assert settings.llm_prompt_max_tokens == 3000
    assert settings.chat_history_max_tokens == 500
    assert settings.llm_answer_temperature == 0.2
    assert settings.llm_request_timeout_seconds == 30
    assert settings.groq_reasoning_effort == "low"
    assert settings.llm_budget_headroom == 0.8


def test_m3_provider_limit_defaults() -> None:
    settings = bare_settings()

    assert (settings.groq_daily_token_limit, settings.groq_daily_request_limit) == (200000, 100)
    assert (settings.groq_minute_token_limit, settings.groq_minute_request_limit) == (8000, 10)
    assert settings.gemini_daily_request_limit == 500
    assert settings.gemini_minute_request_limit == 15
    assert settings.gemini_minute_token_limit == 250000
    assert settings.gemini_daily_token_cap == 1000000


def test_m3_request_limit_defaults() -> None:
    settings = bare_settings()

    assert settings.chat_max_message_chars == 1000
    assert settings.chat_messages_per_ip_per_hour == 10
    assert settings.chat_messages_per_ip_per_day == 20
    assert settings.chat_max_conversations_per_customer == 20
    assert settings.login_window_minutes == 15
    assert settings.login_failures_per_ip == 10
    assert settings.login_failures_per_account == 20


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("retrieval_candidates", 4),
        ("retrieval_candidates", 101),
        ("retrieval_top_k", 0),
        ("retrieval_top_k", 6),
        ("rrf_k", 0),
        ("hnsw_ef_search", 0),
        ("hnsw_ef_search", 1001),
        ("abstain_min_cosine", -1.01),
        ("abstain_min_cosine", 1.01),
        ("llm_answer_max_tokens", 49),
        ("llm_prompt_max_tokens", 499),
        ("chat_history_max_tokens", -1),
        ("llm_answer_temperature", -0.1),
        ("llm_answer_temperature", 2.1),
        ("llm_request_timeout_seconds", 0),
        ("llm_budget_headroom", 0),
        ("llm_budget_headroom", 1.01),
        ("chat_max_message_chars", 0),
        ("chat_max_message_chars", 4001),
        ("chat_messages_per_ip_per_hour", 0),
        ("chat_messages_per_ip_per_day", 0),
        ("chat_max_conversations_per_customer", 0),
        ("login_window_minutes", 0),
        ("login_window_minutes", 1441),
        ("login_failures_per_ip", 0),
        ("login_failures_per_account", 0),
    ],
)
def test_m3_settings_reject_values_out_of_bounds(field: str, value: float) -> None:
    with pytest.raises(ValidationError, match=field):
        bare_settings(**{field: value})


def test_m3_bounds_are_accepted() -> None:
    settings = bare_settings(
        retrieval_candidates=5,
        retrieval_top_k=5,
        hnsw_ef_search=5,
        llm_budget_headroom=1,
        chat_max_message_chars=4000,
        login_window_minutes=1440,
    )

    assert settings.retrieval_candidates == settings.retrieval_top_k == 5


def test_reasoning_effort_must_be_a_known_value() -> None:
    with pytest.raises(ValidationError, match="groq_reasoning_effort"):
        bare_settings(groq_reasoning_effort="extreme")


def test_top_k_can_never_exceed_candidates() -> None:
    """The bounds alone keep RETRIEVAL_TOP_K <= RETRIEVAL_CANDIDATES; the validator is a guard."""
    top_k = Settings.model_fields["retrieval_top_k"].metadata
    candidates = Settings.model_fields["retrieval_candidates"].metadata
    top_k_max = next(m.le for m in top_k if getattr(m, "le", None) is not None)
    candidates_min = next(m.ge for m in candidates if getattr(m, "ge", None) is not None)

    assert top_k_max <= candidates_min


def test_ef_search_must_cover_the_candidates() -> None:
    """R8: HNSW can't return more rows than ef_search, so it must be at least the top-N."""
    with pytest.raises(ValidationError, match="HNSW_EF_SEARCH"):
        bare_settings(retrieval_candidates=20, hnsw_ef_search=19)

    assert bare_settings(retrieval_candidates=20, hnsw_ef_search=20).hnsw_ef_search == 20


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("a/one,b/two", ["a/one", "b/two"]),
        (" a/one , b/two ,", ["a/one", "b/two"]),
        ('["not","json"]', ['["not"', '"json"]']),  # split on commas, never JSON-parsed
    ],
)
def test_groq_answer_models_split_on_commas(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: list[str]
) -> None:
    monkeypatch.setenv("GROQ_ANSWER_MODELS", raw)

    assert bare_settings().groq_answer_models == expected


@pytest.mark.parametrize("raw", ["", " , ,"])
def test_groq_answer_models_must_not_be_empty(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("GROQ_ANSWER_MODELS", raw)

    with pytest.raises(ValidationError, match="GROQ_ANSWER_MODELS"):
        bare_settings()


def test_blank_provider_keys_mean_not_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "")
    monkeypatch.setenv("GOOGLE_API_KEY", "")

    settings = bare_settings()

    assert (settings.groq_api_key, settings.google_api_key) == (None, None)


def test_provider_keys_are_hidden_from_reprs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "gsk-canary")
    monkeypatch.setenv("GOOGLE_API_KEY", "google-canary")

    settings = bare_settings()

    assert settings.groq_api_key is not None
    assert settings.groq_api_key.get_secret_value() == "gsk-canary"
    assert "canary" not in repr(settings)


@pytest.mark.parametrize("name", M3_VARS)
def test_m3_variable_documented_in_env_example(name: str) -> None:
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")

    assert f"\n{name}=" in text


def test_env_example_names_where_the_provider_limits_come_from() -> None:
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")

    for source in ("console.groq.com", "AI Studio", "our own cap"):
        assert source in text


# ---------- M4 graph settings (spec 06: R4, R5, R12, R34) ----------


def test_checkpoint_url_blank_means_not_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHECKPOINT_DATABASE_URL", "")

    assert bare_settings().checkpoint_database_url is None


@pytest.mark.parametrize("scheme", ["postgresql+psycopg", "postgresql"])
def test_checkpoint_url_accepts_both_schemes(monkeypatch: pytest.MonkeyPatch, scheme: str) -> None:
    monkeypatch.setenv("CHECKPOINT_DATABASE_URL", f"{scheme}://u:canary@host/db")

    url = bare_settings().checkpoint_database_url

    assert url is not None
    assert url.get_secret_value().startswith(f"{scheme}://")
    assert "canary" not in repr(bare_settings())


def test_m4_defaults() -> None:
    settings = bare_settings()

    assert settings.checkpoint_database_url is None
    assert settings.chat_history_messages == 10
    assert settings.chat_max_llm_calls_per_turn == 4
    assert settings.conversation_polls_per_ip_per_minute == 60


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CHAT_HISTORY_MESSAGES", "1"),
        ("CHAT_HISTORY_MESSAGES", "51"),
        ("CHAT_MAX_LLM_CALLS_PER_TURN", "0"),
        ("CHAT_MAX_LLM_CALLS_PER_TURN", "5"),
        ("CONVERSATION_POLLS_PER_IP_PER_MINUTE", "0"),
    ],
)
def test_m4_bounds_are_enforced(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError, match=name.lower()):
        bare_settings()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CHAT_HISTORY_MESSAGES", "2"),
        ("CHAT_HISTORY_MESSAGES", "50"),
        ("CHAT_MAX_LLM_CALLS_PER_TURN", "4"),
    ],
)
def test_m4_bounds_accept_the_edges(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)

    assert bare_settings() is not None


@pytest.mark.parametrize("name", M4_VARS)
def test_m4_variable_documented_in_env_example(name: str) -> None:
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")

    assert f"\n{name}=" in text


def test_checkpoint_url_documented_in_app_env_example() -> None:
    text = (REPO_ROOT / "deploy" / "app.env.example").read_text(encoding="utf-8")

    assert "\nCHECKPOINT_DATABASE_URL=" in text
