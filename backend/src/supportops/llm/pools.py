"""One daily pool per chain model, with caps from settings (spec 04, R26, R30; ADR-0018).

No LangChain imports: the route checks the budget before anything heavy is loaded.
"""

import logging
import math
from dataclasses import dataclass
from typing import Literal

from supportops.config import Settings

logger = logging.getLogger(__name__)

_warned_no_gemini = False


@dataclass(frozen=True)
class Pool:
    """A model's own daily budget: Groq's free-tier limits are per model, not per account."""

    provider: Literal["groq", "google"]
    model: str
    daily_token_cap: int
    daily_request_cap: int

    @property
    def key(self) -> str:
        """The `rate_counters.key` of this pool, such as "groq:openai/gpt-oss-120b"."""
        return f"{self.provider}:{self.model}"


def answer_pools(settings: Settings) -> list[Pool]:
    """The answer chain's pools in chain order: the Groq models, then Gemini if it has a key.

    Groq caps keep `LLM_BUDGET_HEADROOM` of the provider limit, so the demo stops before the
    provider does. Gemini's token cap is our own number, so no headroom is applied to it.
    """
    global _warned_no_gemini
    headroom = settings.llm_budget_headroom
    pools = [
        Pool(
            provider="groq",
            model=model,
            daily_token_cap=math.floor(settings.groq_daily_token_limit * headroom),
            daily_request_cap=math.floor(settings.groq_daily_request_limit * headroom),
        )
        for model in settings.groq_answer_models
    ]
    if settings.google_api_key is None:
        if not _warned_no_gemini:
            logger.warning("GOOGLE_API_KEY is not set: the answer chain has no Gemini fallback")
            _warned_no_gemini = True
        return pools
    pools.append(
        Pool(
            provider="google",
            model=settings.gemini_answer_model,
            daily_token_cap=settings.gemini_daily_token_cap,
            daily_request_cap=math.floor(settings.gemini_daily_request_limit * headroom),
        )
    )
    return pools


def max_call_tokens(settings: Settings) -> int:
    """The most tokens one answer call can use: the prompt cap plus the answer cap."""
    return settings.llm_prompt_max_tokens + settings.llm_answer_max_tokens
