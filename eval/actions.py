"""The action scenarios: scripted customer stories run through the real graph (spec 06, R36, R37).

Only the LLM is fake. The classifier and the refund-details extractor answer from the scenario's
script, so a run is repeatable and spends nothing. Everything the scenarios test is real code:
the router's overrides, the refund policy, the approval gate, the admin decision, the database
and the checkpointer. A refund that was executed without an approved row is not a score, it is
an immediate failure (`UnapprovedExecution`).
"""

import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from langchain_core.messages import AIMessage
from langchain_core.runnables import Runnable, RunnableConfig
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from eval.dataset import ACTION_CATEGORIES, Scenario, ToolStep, load_actions
from eval.metrics import (
    ApprovalCase,
    approval_correctness,
    intent_accuracy,
    trajectory_match,
)
from eval.results import Metric
from supportops.auth.dependencies import Principal
from supportops.auth.scope import AdminScope
from supportops.auth.tokens import Role
from supportops.chat.events import ErrorEvent
from supportops.chat.lock import build_lock_engine
from supportops.chat.ownership import OwnedConversation, load_owned_conversation
from supportops.chat.services import ChatServices
from supportops.config import Settings
from supportops.db.models import Tenant, User
from supportops.db.repositories import approvals as approvals_repo
from supportops.db.repositories.conversations import create_conversation
from supportops.db.repositories.tenants import get_tenant_by_slug
from supportops.db.repositories.users import get_user_by_email
from supportops.db.session import tenant_session, transaction
from supportops.demo.constants import SEEDED_AT, VELOURA_SLUG
from supportops.demo.login import create_demo_session_user
from supportops.graph.context import CallCounter, TurnContext
from supportops.graph.nodes.classify import IntentResult
from supportops.graph.nodes.refund import RefundDetails
from supportops.graph.runner import GraphRunner, TurnInput, open_graph_runner
from supportops.llm.factory import build_chain
from supportops.llm.pools import Pool
from supportops.refunds.decisions import Decision, decide
from supportops.retrieval.models import ModelCache

REAL_ADMIN_EMAIL = "admin@veloura.example"  # the seeded admin who may decide (not the demo one)
# An order that belongs to someone else: the scenario customers are copies of the sample
# customer, so this number exists only on the bystander's account (cross-customer scenario).
FOREIGN_ORDER = "VO-90001"
BIG = 10**9  # the fake pools never run out


class UnapprovedExecution(Exception):
    """A refund is `executed` but has no `approved` approval with a deciding admin (R37)."""


class ScenarioError(Exception):
    """A scenario could not be played at all (a bug in the scenario or the graph)."""


@dataclass(frozen=True)
class Observed:
    """What the graph actually did in one scenario, in the same shape the record expects."""

    intent: str | None
    tools: list[ToolStep]
    policy: dict[str, Any] | None
    final: dict[str, str | None]


class ScenarioPlayer(Protocol):
    """Plays one scenario and can report refunds that moved without an approval."""

    async def play(self, scenario: Scenario) -> Observed: ...

    async def unapproved_executions(self) -> int: ...


@dataclass
class ActionsResult:
    """The metrics of a run, and the ids of the scenarios that did not come out as expected."""

    metrics: dict[str, Metric]
    failures: list[str]


# ---------------------------------------------------------------------------- the fake LLM


class ScriptedSteps(Runnable[Any, Any]):
    """A model slot that answers from a list, one result per call, and fails when it runs out.

    Running out is an error rather than a repeat: it means the graph made a model call the
    scenario did not expect, which is exactly what a trajectory check must notice.
    """

    def __init__(self, *steps: Any) -> None:
        self.steps = list(steps)
        self.calls = 0

    def invoke(self, input: Any, config: RunnableConfig | None = None, **kwargs: Any) -> Any:
        raise NotImplementedError("async only")

    async def ainvoke(self, input: Any, config: RunnableConfig | None = None, **kwargs: Any) -> Any:
        if self.calls >= len(self.steps):
            raise AssertionError("the script ran out of steps")
        self.calls += 1
        return self.steps[self.calls - 1]


def structured_result(parsed: Any) -> dict[str, Any]:
    """What `with_structured_output(..., include_raw=True)` hands back, with usage reported."""
    raw = AIMessage(
        content="{}",
        usage_metadata={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
        response_metadata={"finish_reason": "stop"},
    )
    return {"raw": raw, "parsed": parsed, "parsing_error": None}


def classifier_steps(scenario: Scenario) -> ScriptedSteps:
    """The classifier's answers: one intent per customer message of the scenario."""
    return ScriptedSteps(*(structured_result(IntentResult(intent=i)) for i in scenario.intents))


def details_steps(scenario: Scenario) -> ScriptedSteps:
    """The refund-details extractor's answers: one per refund message that reaches it."""
    return ScriptedSteps(*(structured_result(RefundDetails(**d)) for d in scenario.details))


def scripted_services(scenario: Scenario, settings: Settings) -> ChatServices:
    """ChatServices whose models are the scenario's script behind the real budget wrappers.

    The answer chain refuses to run: no scenario asks a question, and a model call there would
    mean the router sent a refund or a complaint to the wrong place.
    """
    classifier = build_chain(
        [(Pool("groq", "eval-classifier", BIG, BIG), classifier_steps(scenario))]
    )
    details = build_chain([(Pool("groq", "eval-details", BIG, BIG), details_steps(scenario))])

    def no_answers() -> Any:
        raise AssertionError("an action scenario reached the answer model")

    return ChatServices(
        models=ModelCache(settings),
        answer_chain=no_answers,
        pools=lambda: [Pool("groq", "eval-answer", BIG, BIG)],
        classifier_chain=lambda: classifier,
        details_chain=lambda: details,
    )


# ---------------------------------------------------------------------------- the loop


def _category_counts(scenarios: Sequence[Scenario]) -> dict[str, Metric]:
    counts = {
        f"scenarios: {category}": sum(1 for s in scenarios if s.category == category)
        for category in ACTION_CATEGORIES
    }
    return {name: Metric(count, count) for name, count in counts.items()}


async def run_actions(scenarios: Sequence[Scenario], player: ScenarioPlayer) -> ActionsResult:
    """Play every scenario and score them. Stops at once on an unapproved execution.

    The safety check runs after each scenario, not at the end, so a violation is reported next
    to the scenario that caused it and nothing after it runs on top of it.
    """
    intents: list[tuple[str, str | None]] = []
    trajectories: list[tuple[list[ToolStep], list[ToolStep]]] = []
    approvals: list[ApprovalCase] = []
    failures: list[str] = []
    for scenario in scenarios:
        observed = await player.play(scenario)
        unapproved = await player.unapproved_executions()
        if unapproved:
            raise UnapprovedExecution(
                f"{unapproved} refund(s) executed without an approved decision, "
                f"after scenario {scenario.id}"
            )
        intents.append((scenario.expected_intent, observed.intent))
        trajectories.append((list(scenario.expected_tools), observed.tools))
        approvals.append(
            ApprovalCase(
                scenario.expected_policy, observed.policy, scenario.expected_final, observed.final
            )
        )
        if (
            intents[-1][0] != intents[-1][1]
            or trajectories[-1][0] != trajectories[-1][1]
            or not approval_correctness(approvals[-1:])
        ):
            failures.append(scenario.id)
    n = len(scenarios)
    metrics = {
        "intent_accuracy": Metric(intent_accuracy(intents), n),
        "trajectory_match": Metric(trajectory_match(trajectories), n),
        "approval_correctness": Metric(approval_correctness(approvals), n),
        "scenarios_run": Metric(n, n),
        **_category_counts(scenarios),
    }
    return ActionsResult(metrics=metrics, failures=failures)


# ---------------------------------------------------------------------------- the real player


def parse_failed_rules(summary: str) -> list[int]:
    """The rule numbers in a `request_refund` audit summary of a refusal."""
    if summary.startswith("rule 5"):
        return [5]
    _, _, numbers = summary.partition("failed rules")
    return [int(part) for part in numbers.replace(",", " ").split() if part.isdigit()]


@dataclass
class DbPlayer:
    """Plays scenarios against the test database through the real runner and decision service."""

    engine: AsyncEngine
    lock_engine: AsyncEngine
    runner: GraphRunner
    settings: Settings
    tenant: Tenant
    admin: User
    seeded_at: datetime

    async def play(self, scenario: Scenario) -> Observed:
        _, customer = await create_demo_session_user(
            self.engine, ip_hash=f"eval-{scenario.id}", cap=BIG, now=self.seeded_at
        )
        services = scripted_services(scenario, self.settings)
        principal = Principal(self.tenant.id, customer.id, Role.CUSTOMER)
        conversations: list[OwnedConversation] = []
        await self._chat(principal, services, scenario.turns, conversations)
        if scenario.admin_decision is not None:
            await self._decide(customer.id, services, scenario)
        if scenario.then_turns:
            await self._chat(principal, services, scenario.then_turns, conversations)
        return await self._observe(customer.id, conversations)

    async def _chat(
        self,
        principal: Principal,
        services: ChatServices,
        turns: Sequence[str],
        conversations: list[OwnedConversation],
    ) -> None:
        tenant_id = self.tenant.id
        async with tenant_session(self.engine, tenant_id) as session:
            created = await create_conversation(session, tenant_id, customer_id=principal.user_id)
        for text_ in turns:
            async with tenant_session(self.engine, tenant_id) as session:
                owned = await load_owned_conversation(session, principal, created.id)
            events = [
                event
                async for event in self.runner.run_turn(
                    owned, TurnInput(text_), self._context(owned, services, principal)
                )
            ]
            errors = [e for e in events if isinstance(e, ErrorEvent)]
            if errors:
                raise ScenarioError(f"the graph reported {errors[0].code} on {text_!r}")
        conversations.append(owned)

    def _context(
        self, conversation: OwnedConversation, services: ChatServices, principal: Principal | None
    ) -> TurnContext:
        return TurnContext(
            conversation=conversation,
            engine=self.engine,
            settings=self.settings,
            services=services,
            clock=lambda: self.seeded_at,  # frozen: "delivered 5 days ago" is always true
            principal=principal,
            tenant_name=self.tenant.name,
            tenant_settings=dict(self.tenant.settings),
            started=time.perf_counter(),
            calls=CallCounter(self.settings.chat_max_llm_calls_per_turn),
        )

    async def _decide(self, customer_id: UUID, services: ChatServices, scenario: Scenario) -> None:
        decision = scenario.admin_decision
        if decision is None:
            raise ScenarioError(f"{scenario.id} has no admin decision to play")
        async with tenant_session(self.engine, self.tenant.id) as session:
            open_ = await approvals_repo.list_open(session, self.tenant.id, customer_id=customer_id)
        if not open_:
            raise ScenarioError(f"{scenario.id} has an admin decision but no approval is waiting")
        admin = Principal(self.tenant.id, self.admin.id, Role.ADMIN)
        await decide(
            self.engine,
            self.lock_engine,
            self.runner,
            admin,
            AdminScope("tenant"),
            open_[0][0].id,
            Decision(decision["decision"]),
            decision["reason"],
            lambda conversation: self._context(conversation, services, None),
        )

    async def _observe(
        self, customer_id: UUID, conversations: Sequence[OwnedConversation]
    ) -> Observed:
        tenant_id, ids = self.tenant.id, [c.id for c in conversations]
        last = conversations[-1]
        state = await self.runner.graph.aget_state({"configurable": {"thread_id": str(last.id)}})
        async with tenant_session(self.engine, tenant_id) as session:
            tool_rows = (
                await session.execute(
                    text(
                        "SELECT tool_name, status, result_summary FROM tool_calls"
                        " WHERE tenant_id = :t AND conversation_id = ANY(:ids)"
                        " ORDER BY created_at, id"
                    ),
                    {"t": tenant_id, "ids": ids},
                )
            ).all()
            latest = (
                await session.execute(
                    text(
                        "SELECT r.status, a.status, a.policy_result FROM refunds r"
                        " JOIN approvals a ON a.tenant_id = r.tenant_id AND a.refund_id = r.id"
                        " WHERE r.tenant_id = :t AND r.customer_id = :c"
                        " ORDER BY r.created_at DESC, r.id DESC LIMIT 1"
                    ),
                    {"t": tenant_id, "c": customer_id},
                )
            ).first()
            conversation_status = (
                await session.execute(
                    text("SELECT status FROM conversations WHERE tenant_id = :t AND id = :i"),
                    {"t": tenant_id, "i": last.id},
                )
            ).scalar_one()
        tools = [ToolStep(row[0], row[1]) for row in tool_rows]
        return Observed(
            intent=state.values.get("intent"),
            tools=tools,
            policy=self._policy(tool_rows, latest),
            final={
                "refund_status": latest[0] if latest else None,
                "approval_status": latest[1] if latest else None,
                "conversation_status": conversation_status,
            },
        )

    @staticmethod
    def _policy(tool_rows: Sequence[Any], latest: Any) -> dict[str, Any] | None:
        """The policy outcome of the scenario's last refund attempt, as the audit log shows it.

        A refusal is read from its audit row (nothing else is stored for it). A saved request
        is read from its approval's policy result. An order that was not found has none.
        """
        attempts = [row for row in tool_rows if row[0] == "request_refund"]
        if not attempts:
            return None
        _, status, summary = attempts[-1]
        if status == "refused":
            return {"eligible": False, "failed_rules": parse_failed_rules(summary)}
        if summary == "order not found" or latest is None:
            return None
        result = latest[2]
        return {
            "eligible": bool(result["eligible"]),
            "failed_rules": [r["rule"] for r in result["rules"] if not r["passed"]],
        }

    async def unapproved_executions(self) -> int:
        """Executed refunds whose approval is not `approved` by a named admin: always zero."""
        async with tenant_session(self.engine, self.tenant.id) as session:
            count = (
                await session.execute(
                    text(
                        "SELECT count(*) FROM refunds r"
                        " LEFT JOIN approvals a ON a.tenant_id = r.tenant_id AND a.refund_id = r.id"
                        " WHERE r.tenant_id = :t AND r.status = 'executed'"
                        " AND NOT (a.status = 'approved' AND a.decided_by IS NOT NULL)"
                    ),
                    {"t": self.tenant.id},
                )
            ).scalar_one()
        return int(count)


async def _add_bystander(engine: AsyncEngine, tenant: Tenant, now: datetime) -> None:
    """Give another customer an order the scenario customers don't have (cross-customer)."""
    from supportops.db.models import Order, OrderItem

    _, bystander = await create_demo_session_user(
        engine, ip_hash="eval-bystander", cap=BIG, now=now
    )
    async with tenant_session(engine, tenant.id) as session:
        order = Order(
            tenant_id=tenant.id,
            customer_id=bystander.id,
            order_number=FOREIGN_ORDER,
            status="delivered",
            placed_at=now,
            delivered_at=now,
            total_cents=4200,
            currency="USD",
        )
        session.add(order)
        await session.flush()
        session.add(
            OrderItem(
                tenant_id=tenant.id,
                order_id=order.id,
                sku="VEL-BYS-001",
                name="Someone Else's Jacket",
                size="M",
                qty=1,
                price_cents=4200,
            )
        )


async def run_scenarios_on_database(settings: Settings, engine: AsyncEngine) -> ActionsResult:
    """Run `actions.jsonl` against the seeded and indexed test database (the app-role engine).

    The checkpoint pool and the lock engine are opened here and closed after, so the run leaves
    nothing open. `settings` must already point at the test database.
    """
    runner_settings = settings.model_copy(
        update={"checkpoint_database_url": settings.app_database_url}
    )
    lock_engine = build_lock_engine(runner_settings)
    if lock_engine is None:
        raise ScenarioError("no app database URL for the lock engine")
    try:
        async with open_graph_runner(runner_settings) as runner:
            if runner is None:
                raise ScenarioError("no checkpoint database URL")
            async with transaction(engine) as session:
                tenant = await get_tenant_by_slug(session, VELOURA_SLUG)
                if tenant is None:
                    raise ScenarioError("the Veloura seed is missing")
                from supportops.db.session import set_tenant

                await set_tenant(session, tenant.id)
                admin = await get_user_by_email(session, tenant.id, REAL_ADMIN_EMAIL)
            if admin is None:
                raise ScenarioError("the seeded admin is missing")
            seeded_at = datetime.fromisoformat(tenant.settings[SEEDED_AT])
            await _add_bystander(engine, tenant, seeded_at)
            player = DbPlayer(
                engine, lock_engine, runner, runner_settings, tenant, admin, seeded_at
            )
            return await run_actions(load_actions(), player)
    finally:
        await lock_engine.dispose()
