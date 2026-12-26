"""Application settings, read from environment variables (and `.env` in development)."""

import logging
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

logger = logging.getLogger(__name__)

# HS256 and HMAC-SHA256 keys should be at least as long as the hash output (RFC 7518 §3.2).
MIN_SECRET_BYTES = 32

DEFAULT_GROQ_ANSWER_MODELS = ["openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"]

DEV_CORS_ORIGINS = ["http://localhost:5173"]
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}  # noqa: S104 - a hostname to reject


class Settings(BaseSettings):
    """Typed config so a missing or malformed variable fails at startup, not mid-request."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # Pydantic prints the rejected input by default, which here could be a secret or a DSN.
        hide_input_in_errors=True,
    )

    app_env: str = "development"
    # Database URLs are SecretStr because they hold passwords, and reprs end up in test output.
    # Owner role: migrations and the seeder only, never the running API (R9).
    # SQLAlchemy URL using the psycopg 3 driver, e.g. postgresql+psycopg://user:pw@host/db.
    database_url: SecretStr | None = None
    # App role (supportops_app), which row-level security applies to: the only URL the API uses.
    # Optional so the API can boot (and report "not_configured") before a database exists.
    app_database_url: SecretStr | None = None
    # Only the test suite reads this (backend/tests/conftest.py): a separate Neon `test` branch,
    # so tests that migrate up/down can never touch the dev database.
    test_database_url: SecretStr | None = None
    test_app_database_url: SecretStr | None = None
    # CI only: proves the repository filters work even when RLS is bypassed.
    test_superuser_database_url: SecretStr | None = None
    # Unset = the Vite dev server in development, no origin at all anywhere else.
    cors_origins: list[str] | None = None

    # M0b memory spike (docs/specs/01-...): off by default so normal startup never loads models.
    spike_enabled: bool = False
    # Rerank retrieval candidates with MiniLM-L6 (ADR-0010); false saves its RAM.
    reranker_enabled: bool = True
    # Where fastembed models live; the image bakes them into /app/.models.
    models_dir: Path = Path(".models")
    # Caps onnxruntime threads (ADR-0009); production sets 2, the VM's vCPU count.
    onnx_threads: int = Field(default=4, ge=1)
    # Commit SHA baked in by the image build, so /spike can say which build was measured.
    git_sha: str | None = None
    # Built SPA (index.html + assets/). None = don't serve the SPA (development uses Vite).
    # The image sets /opt/spa.
    spa_dir: Path | None = None

    # Signs session JWTs and CSRF tokens. Optional here; require_secrets() applies the real rule.
    jwt_secret: SecretStr | None = None
    # Keys the HMAC of client IPs, so a stored hash can't be reversed by trying every address.
    ip_hash_secret: SecretStr | None = None
    session_ttl_hours: int = Field(default=24, ge=1)
    # New demo customers allowed per client IP per hour.
    demo_customers_per_hour: int = Field(default=5, ge=1)
    # Proxies in front of the API that append to X-Forwarded-For; 0 = ignore the header.
    trusted_proxy_count: int = Field(default=0, ge=0)
    # Each run wakes Neon, so the minimum stays above its 5-minute idle timeout.
    cleanup_interval_minutes: int = Field(default=360, ge=10)
    # Checked by the seeder, not at API startup: the API never needs it.
    seed_admin_password: SecretStr | None = None

    # M2 ingestion (spec 03). Largest accepted upload, in bytes.
    max_upload_bytes: int = Field(default=2 * 1024 * 1024, ge=1)
    # None = resolved by resolve_worker_defaults() from APP_ENV, like cors_origins.
    worker_in_process: bool | None = None
    worker_poll_seconds: int | None = Field(default=None, ge=1)
    # No heartbeat (R20): the lease must outlast the largest allowed document.
    job_lease_seconds: int = Field(default=300, ge=30)
    job_max_attempts: int = Field(default=3, ge=1)
    # Retry n waits base * 2**(n-1) seconds; tests use 0 so retries run at once.
    job_backoff_base_seconds: int = Field(default=30, ge=0)
    max_pdf_pages: int = Field(default=200, ge=1)
    max_chunks_per_document: int = Field(default=500, ge=1)
    # Characters, not tokens: at 3+ characters per token, 1500 stays under bge-small's 512.
    chunk_size_chars: int = Field(default=1000, ge=200, le=1500)
    chunk_overlap_chars: int = Field(default=150, ge=0)

    # ---- M3 retrieval (spec 04: R8, R11, R12, R33) ----
    # Top-N per search side, and how many candidates the reranker sees.
    retrieval_candidates: int = Field(default=20, ge=5, le=100)
    # Chunks kept for the prompt.
    retrieval_top_k: int = Field(default=5, ge=1, le=5)
    # The k in RRF's 1 / (k + rank); 60 is the value from the original paper.
    rrf_k: int = Field(default=60, ge=1)
    # HNSW returns at most ef_search rows, so it must cover retrieval_candidates.
    hnsw_ef_search: int = Field(default=100, ge=1, le=1000)
    # Abstain before the LLM when the top chunk scores below these (R33). Chosen by the
    # deterministic eval's sweep, docs/eval/results/2026-12-23-97a1b97.json (midpoint rule; any
    # value inside the gap that file records makes the same decisions on the golden set),
    # with embedder BAAI/bge-small-en-v1.5 and reranker Xenova/ms-marco-MiniLM-L-6-v2. Valid only
    # for those models: change a model, rerun the sweep.
    # Scorer `rerank`: MiniLM scores are raw logits (about -11 to +11), not 0-1.
    abstain_min_rerank_score: float = -5.131
    # Scorer `cosine`: used when RERANKER_ENABLED is false.
    abstain_min_cosine: float = Field(default=0.6254, ge=-1, le=1)

    # ---- M3 LLM chain (R19, R21, R26, R30) ----
    groq_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = None
    # NoDecode: a comma-separated string, never parsed as JSON (see split_model_list).
    groq_answer_models: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: list(DEFAULT_GROQ_ANSWER_MODELS)
    )
    gemini_answer_model: str = "gemini-3.5-flash-lite"
    llm_answer_max_tokens: int = Field(default=800, ge=50)
    # Estimated tokens (characters / 3) for system message, history, chunks and question.
    llm_prompt_max_tokens: int = Field(default=3000, ge=500)
    chat_history_max_tokens: int = Field(default=500, ge=0)
    llm_answer_temperature: float = Field(default=0.2, ge=0, le=2)
    llm_request_timeout_seconds: float = Field(default=30, gt=0)
    groq_reasoning_effort: Literal["low", "medium", "high"] = "low"
    # Share of each provider's daily limit the demo may use, leaving room for mistakes.
    llm_budget_headroom: float = Field(default=0.8, gt=0, le=1)
    # Provider limits, per model (console.groq.com/settings/limits, AI Studio, 2026-12-21).
    groq_daily_token_limit: int = Field(default=200000, ge=1)
    groq_daily_request_limit: int = Field(default=100, ge=1)
    # Recorded, not enforced until M6.
    groq_minute_token_limit: int = Field(default=8000, ge=1)
    groq_minute_request_limit: int = Field(default=10, ge=1)
    gemini_daily_request_limit: int = Field(default=500, ge=1)
    gemini_minute_request_limit: int = Field(default=15, ge=1)
    gemini_minute_token_limit: int = Field(default=250000, ge=1)
    # Our own cap: Gemini's free tier has no daily token limit. No headroom applied.
    gemini_daily_token_cap: int = Field(default=1000000, ge=1)

    # ---- M3 request limits (R39, R40, R43, D4) ----
    chat_max_message_chars: int = Field(default=1000, ge=1, le=4000)
    chat_messages_per_ip_per_hour: int = Field(default=10, ge=1)
    chat_messages_per_ip_per_day: int = Field(default=20, ge=1)
    chat_max_conversations_per_customer: int = Field(default=20, ge=1)
    login_window_minutes: int = Field(default=15, ge=1, le=1440)
    login_failures_per_ip: int = Field(default=10, ge=1)
    login_failures_per_account: int = Field(default=20, ge=1)

    # ---- M4 graph (spec 06: R4, R5, R12, R34) ----
    # App role on the DIRECT (non-pooled) Neon host: LangGraph's checkpointer needs session-level
    # connections. Unset = no graph runner, so chat answers 503 like a missing Groq key.
    checkpoint_database_url: SecretStr | None = None
    # How many past messages the graph passes to the model as history (R4).
    chat_history_messages: int = Field(default=10, ge=2, le=50)
    # Hard cap on model calls in one turn, classifier included (R12).
    chat_max_llm_calls_per_turn: int = Field(default=4, ge=1, le=4)
    # Reload polls (GET /conversations...) per client IP per minute (R34).
    conversation_polls_per_ip_per_minute: int = Field(default=60, ge=1)

    @field_validator(
        "database_url",
        "app_database_url",
        "test_database_url",
        "test_app_database_url",
        "test_superuser_database_url",
        "checkpoint_database_url",
        "jwt_secret",
        "ip_hash_secret",
        "seed_admin_password",
        "groq_api_key",
        "google_api_key",
        "worker_in_process",
        "worker_poll_seconds",
        "spa_dir",
        mode="before",
    )
    @classmethod
    def empty_is_none(cls, value: object) -> object:
        """A blank value (as in .env.example) means "not configured", not an empty value."""
        return None if value == "" else value

    @field_validator("groq_answer_models", mode="before")
    @classmethod
    def split_model_list(cls, value: object) -> object:
        """Read GROQ_ANSWER_MODELS as "a,b,c": model IDs hold slashes, and JSON is easy to typo.

        Empty entries are dropped; an empty list is refused, because the chain needs a model.
        """
        if isinstance(value, str):
            value = [part.strip() for part in value.split(",")]
        if isinstance(value, list):
            value = [item for item in value if item]
            if not value:
                raise ValueError("GROQ_ANSWER_MODELS must name at least one model")
        return value

    @model_validator(mode="after")
    def retrieval_sizes_fit(self) -> "Settings":
        """Keep the retrieval sizes consistent (R8, R11).

        HNSW returns at most ef_search rows, so a smaller value would silently cut the top-N.
        """
        if self.retrieval_top_k > self.retrieval_candidates:
            raise ValueError("RETRIEVAL_TOP_K must not exceed RETRIEVAL_CANDIDATES")
        if self.hnsw_ef_search < self.retrieval_candidates:
            raise ValueError("HNSW_EF_SEARCH must be at least RETRIEVAL_CANDIDATES")
        return self

    @model_validator(mode="after")
    def no_localhost_cors_outside_development(self) -> "Settings":
        """Credentialed CORS must never trust a localhost page outside development (SR3).

        Enforced at startup, so a leftover dev origin can't be deployed by mistake.
        """
        if self.cors_origins is None:
            self.cors_origins = DEV_CORS_ORIGINS if self.app_env == "development" else []
        if self.app_env != "development":
            local = [o for o in self.cors_origins if urlsplit(o).hostname in LOCAL_HOSTS]
            if local:
                msg = f"CORS_ORIGINS has local origins {local}, only allowed in development"
                raise ValueError(msg)
        return self

    @model_validator(mode="after")
    def resolve_worker_defaults(self) -> "Settings":
        """Pick worker defaults from APP_ENV when they aren't set (R13, R23).

        Outside development the worker runs in the API and polls rarely, so a forgotten env
        var on a host can't keep Neon awake by polling every 5 seconds.
        """
        development = self.app_env == "development"
        if self.worker_in_process is None:
            self.worker_in_process = not development
        if self.worker_poll_seconds is None:
            self.worker_poll_seconds = 5 if development else 600
        return self

    @model_validator(mode="after")
    def overlap_below_chunk_size(self) -> "Settings":
        """An overlap as large as the chunk would make the splitter loop on the same text."""
        if self.chunk_overlap_chars >= self.chunk_size_chars:
            raise ValueError("CHUNK_OVERLAP_CHARS must be smaller than CHUNK_SIZE_CHARS")
        return self

    @model_validator(mode="after")
    def require_secrets(self) -> "Settings":
        """Refuse to start with weak signing keys outside development (R40).

        In development a missing key becomes a random one, so a fresh clone runs without setup
        and no default secret exists in the code that could be deployed by mistake.
        """
        for field in ("jwt_secret", "ip_hash_secret"):
            secret: SecretStr | None = getattr(self, field)
            name = field.upper()
            if self.app_env != "development":
                if secret is None or len(secret.get_secret_value().encode()) < MIN_SECRET_BYTES:
                    raise ValueError(
                        f"{name} must be at least {MIN_SECRET_BYTES} bytes "
                        "when APP_ENV is not development"
                    )
            elif secret is None:
                setattr(self, field, SecretStr(secrets.token_urlsafe(MIN_SECRET_BYTES)))
                logger.warning(
                    "%s is not set: using a random one, so sessions end on every restart", name
                )
        return self


@lru_cache
def get_settings() -> Settings:
    """Return one shared Settings instance; FastAPI dependencies and tests can override it."""
    return Settings()
