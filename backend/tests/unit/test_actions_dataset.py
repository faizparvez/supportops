"""The action scenarios file: enough of them, every category, and complete records (AC25, R36)."""

import json

import pytest

from eval.dataset import ACTION_CATEGORIES, ACTIONS_PATH, Scenario, load_actions
from supportops.graph.state import Intent
from supportops.seed.data import VELOURA

ORDER_NUMBERS = {o.order_number for o in VELOURA.users[0].order_templates}
FINAL_FIELDS = {"refund_status", "approval_status", "conversation_status"}


@pytest.fixture(scope="module")
def scenarios() -> list[Scenario]:
    return load_actions()


def test_there_are_at_least_twenty_scenarios_with_unique_ids(scenarios: list[Scenario]) -> None:
    ids = [s.id for s in scenarios]

    assert len(scenarios) >= 20
    assert len(set(ids)) == len(ids)


def test_every_category_is_covered(scenarios: list[Scenario]) -> None:
    covered = {s.category for s in scenarios}

    assert set(ACTION_CATEGORIES) <= covered
    assert covered <= set(ACTION_CATEGORIES), "a category the list doesn't know"


def test_a_duplicate_of_an_executed_refund_is_covered(scenarios: list[Scenario]) -> None:
    assert any(s.category == "duplicate" and "executed" in s.tags for s in scenarios)


def test_every_scenario_states_what_is_expected(scenarios: list[Scenario]) -> None:
    for scenario in scenarios:
        assert scenario.turns, scenario.id
        assert scenario.expected_intent in set(Intent.__args__), scenario.id  # type: ignore[attr-defined]
        assert set(scenario.expected_final) == FINAL_FIELDS, scenario.id
        assert scenario.expected_final["conversation_status"] in {
            "active",
            "escalated",
            "awaiting_approval",
        }, scenario.id
        for step in scenario.expected_tools:
            assert step.status in {"ok", "refused", "error"}, scenario.id
        policy = scenario.expected_policy
        if policy is not None:
            assert isinstance(policy["eligible"], bool), scenario.id
            assert policy["eligible"] == (not policy["failed_rules"]), scenario.id


def test_the_script_has_an_intent_for_every_customer_turn(scenarios: list[Scenario]) -> None:
    for scenario in scenarios:
        turns = len(scenario.turns) + len(scenario.then_turns)
        assert len(scenario.intents) == turns, scenario.id


def test_scenarios_use_fixed_fixtures(scenarios: list[Scenario]) -> None:
    """Order numbers are the seeded sample ones (or the one fixture order owned by someone else)."""
    for scenario in scenarios:
        for detail in scenario.details:
            number = detail.get("order_number")
            assert number is None or number in ORDER_NUMBERS | {"VO-90001"}, scenario.id


def test_a_decision_needs_a_refund_to_decide_on(scenarios: list[Scenario]) -> None:
    for scenario in scenarios:
        if scenario.admin_decision is not None:
            assert scenario.admin_decision["decision"] in {"approve", "reject"}, scenario.id
            assert scenario.expected_final["approval_status"] in {"approved", "rejected"}


def test_the_file_is_one_json_object_per_line() -> None:
    for line in ACTIONS_PATH.read_text(encoding="utf-8").splitlines():
        assert isinstance(json.loads(line), dict)


def test_a_record_missing_a_field_names_its_id(tmp_path: pytest.TempPathFactory) -> None:
    path = tmp_path / "bad.jsonl"  # type: ignore[operator]
    path.write_text('{"id": "act-bad", "category": "eligible"}\n', encoding="utf-8")

    with pytest.raises(ValueError, match="act-bad"):
        load_actions(path)
