"""Per-turn dependencies the graph's nodes need, kept out of checkpointed state (spec 06, R12).

LangGraph passes this as `context=`. It holds live objects (an engine, model chains, a clock),
which can't be serialized and must never be restored from a checkpoint.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.auth.dependencies import Principal
from supportops.chat.ownership import OwnedConversation
from supportops.chat.services import ChatServices
from supportops.config import Settings


class TurnCapReached(Exception):
    """The turn already made its allowed number of model calls (R12)."""


class CallCounter:
    """Counts model calls in one graph invocation, so a loop can never spend without limit.

    One counter per invocation, shared by every node, because the cap is on the whole turn.
    """

    def __init__(self, cap: int) -> None:
        self._cap = cap
        self._taken = 0

    def take(self) -> None:
        """Count one call, or raise TurnCapReached when `cap` calls were already made."""
        if self._taken >= self._cap:
            raise TurnCapReached
        self._taken += 1


@dataclass
class TurnContext:
    """Runtime dependencies for one invocation. Never stored in checkpoints."""

    conversation: OwnedConversation  # only the ownership guard builds one (ADR-0011)
    engine: AsyncEngine
    settings: Settings
    services: ChatServices
    clock: Callable[[], datetime]
    principal: Principal | None  # None on an admin resume
    tenant_name: str
    tenant_settings: Mapping[str, Any]
    started: float
    calls: CallCounter
