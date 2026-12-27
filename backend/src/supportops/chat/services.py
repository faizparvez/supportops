"""What a chat turn needs besides the database: models, the answer chain and its pools
(spec 04, R14, R21, R54).

Nothing heavy is imported at module top; the chain is built on first use. Tests build a
ChatServices from fakes, so the real handler runs without a provider.
"""

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING

from supportops.config import Settings
from supportops.llm.pools import Pool, answer_pools
from supportops.retrieval.models import ModelCache

if TYPE_CHECKING:
    from supportops.llm.factory import AnswerChain


@dataclass
class ChatServices:
    models: ModelCache
    answer_chain: Callable[[], "AnswerChain"]
    pools: Callable[[], list[Pool]]
    # The graph's other chains. None until the test support or `build_chat_services` fills them,
    # so constructors written before the graph still work.
    agent_chain: Callable[[], "AnswerChain"] | None = None
    classifier_chain: Callable[[], "AnswerChain"] | None = None
    details_chain: Callable[[], "AnswerChain"] | None = None


def build_chat_services(settings: Settings, models: ModelCache) -> ChatServices:
    """The production services: the chain is built once, on the first turn that needs it."""

    @cache
    def answer_chain() -> "AnswerChain":
        from supportops.llm.factory import get_model

        return get_model("answer", settings)

    @cache
    def agent_chain() -> "AnswerChain":
        from supportops.llm.factory import get_model

        return get_model("order_agent", settings)

    @cache
    def classifier_chain() -> "AnswerChain":
        from supportops.llm.factory import get_model

        return get_model("classifier", settings)

    @cache
    def details_chain() -> "AnswerChain":
        from supportops.llm.factory import get_model

        return get_model("collect_details", settings)

    return ChatServices(
        models=models,
        answer_chain=answer_chain,
        pools=lambda: answer_pools(settings),
        agent_chain=agent_chain,
        classifier_chain=classifier_chain,
        details_chain=details_chain,
    )
