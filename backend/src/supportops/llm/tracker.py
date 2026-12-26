"""One logical LLM call: its reservations, its attempts and its one `llm_calls` row
(spec 04, R20, R23, R26, R27)."""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.db.repositories.llm_calls import record_llm_call
from supportops.db.session import tenant_session
from supportops.llm import budget
from supportops.llm.budget import Reservation
from supportops.llm.pools import Pool

if TYPE_CHECKING:
    from langchain_core.messages.ai import UsageMetadata

logger = logging.getLogger(__name__)

# The `llm_calls.role` values (the CHECK widened in migration 0005): which job a call did.
LlmRole = Literal["answer", "classifier", "order_agent", "collect_details"]


class PoolFull(Exception):
    """This model's pool has no room: raised before any request, so the chain moves on."""


class BudgetExhausted(Exception):
    """No pool in the chain had room, so no request was sent."""


class ProviderError(Exception):
    """Every model that was tried failed, or the answering model failed mid-stream."""


@dataclass(frozen=True)
class CallOutcome:
    """Which model answered and what it cost."""

    pool: Pool
    position: int
    prompt_tokens: int
    completion_tokens: int
    usage_reported: bool
    latency_ms: int


class LlmCallTracker:
    """Holds what one call reserved and who answered, so cleanup and the usage row are exact.

    `BudgetedModel` reserves, settles and releases through it; `stream_answer` writes the row
    and, in its `finally`, releases whatever a cancelled stream left open.
    """

    def __init__(
        self,
        engine: AsyncEngine,
        *,
        tenant_id: UUID,
        conversation_id: UUID | None,
        role: LlmRole,
        estimate_tokens: int,
        clock: Callable[[], datetime],
        chain: Sequence[Pool],
    ) -> None:
        self.engine = engine
        self.tenant_id = tenant_id
        self.conversation_id = conversation_id
        self.role = role
        self.estimate_tokens = estimate_tokens
        self.clock = clock
        self.chain = list(chain)
        self.sent_any = False
        # How many slots refused with PoolFull, and whether anything else failed before a
        # request was sent (a database error while reserving): see `all_pools_full`.
        self.pools_full = 0
        self.failed_otherwise = False
        self.answered: CallOutcome | None = None
        self.recorded = False
        self.call_id: UUID | None = None
        self._open: list[Reservation] = []
        self._last_tried: Pool | None = None

    async def reserve(self, pool: Pool) -> Reservation:
        """Reserve the call's estimate in `pool`, or raise PoolFull so the chain moves on."""
        try:
            reservation = await budget.reserve(
                self.engine, pool, tokens=self.estimate_tokens, now=self.clock()
            )
        except Exception:
            self.failed_otherwise = True
            raise
        if reservation is None:
            self.pools_full += 1
            raise PoolFull(pool.key)
        self._open.append(reservation)
        self.sent_any = True
        self._last_tried = pool
        return reservation

    @property
    def all_pools_full(self) -> bool:
        """True only when nothing was sent because every slot tried was full. A database
        error while reserving is not a full budget, so it must not say so to the customer."""
        return not self.sent_any and self.pools_full > 0 and not self.failed_otherwise

    async def release(self, reservation: Reservation) -> None:
        """Give the reservation's tokens back. Idempotent: a second call does nothing."""
        if reservation not in self._open:
            return
        self._open.remove(reservation)
        await budget.release(self.engine, reservation)

    async def settle(
        self,
        reservation: Reservation,
        usage: "UsageMetadata | None",
        *,
        position: int,
        latency_ms: int,
    ) -> None:
        """Replace the reservation with the reported usage (or keep the estimate) and note
        which model answered."""
        if reservation in self._open:
            self._open.remove(reservation)
        if usage is None:
            prompt, completion, reported = self.estimate_tokens, 0, False
        else:
            prompt, completion, reported = usage["input_tokens"], usage["output_tokens"], True
        await budget.settle(self.engine, reservation, used=prompt + completion)
        self.answered = CallOutcome(
            pool=reservation.pool,
            position=position,
            prompt_tokens=prompt,
            completion_tokens=completion,
            usage_reported=reported,
            latency_ms=latency_ms,
        )

    def attempt_failed(self, pool: Pool, error: Exception) -> None:
        """Log a failed attempt. Only the class name: provider messages can echo the prompt."""
        logger.warning(
            "LLM attempt failed: provider=%s model=%s error=%s",
            pool.provider,
            pool.model,
            type(error).__name__,
        )

    async def release_open(self) -> None:
        """Release every reservation that was neither settled nor released (a cancelled stream)."""
        for reservation in list(self._open):
            await self.release(reservation)

    async def record(self, status: Literal["ok", "error", "refused"]) -> UUID | None:
        """Write the call's one `llm_calls` row. Only the first call writes; later ones return None.

        `ok` names the model that answered; `refused` names the chain's first model (nothing was
        sent); `error` names the last model tried.
        """
        if self.recorded:
            return None
        self.recorded = True
        outcome = self.answered if status == "ok" else None
        if outcome is not None:
            pool = outcome.pool
            prompt, completion = outcome.prompt_tokens, outcome.completion_tokens
            reported, latency, fallback = (
                outcome.usage_reported,
                outcome.latency_ms,
                outcome.position != 0,
            )
        else:
            pool = self._last_tried if status == "error" and self._last_tried else self.chain[0]
            prompt, completion, reported, latency = 0, 0, False, None
            fallback = pool != self.chain[0]
        async with tenant_session(self.engine, self.tenant_id) as session:
            self.call_id = await record_llm_call(
                session,
                self.tenant_id,
                conversation_id=self.conversation_id,
                role=self.role,
                provider=pool.provider,
                model=pool.model,
                prompt_tokens=prompt,
                completion_tokens=completion,
                usage_reported=reported,
                latency_ms=latency,
                fallback_used=fallback,
                status=status,
            )
        return self.call_id
