"""Acceptance tests for spec 06 (M4 and M5) that read repository text, so they run without a
database: the refund policy's rule 5 as the architecture states it (AC26) and the runbook's
"Migrations before merge" section (AC33).
"""

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def read(relative: str) -> str:
    return (REPO / relative).read_text(encoding="utf-8")


# AC26 (the docs say what the index and the policy enforce, word for word)
def test_architecture_states_rule_5_as_the_policy_enforces_it() -> None:
    architecture = read("docs/01-architecture.md")

    assert (
        "no `requested`, `approved` or `executed` refund exists for the order in any "
        "conversation, except this conversation's own `requested` refund (replay)"
    ) in architecture


# AC26 (the code agrees with the docs: the same statuses in the policy and in the index)
def test_the_policy_and_the_index_use_the_same_open_statuses() -> None:
    policy = read("backend/src/supportops/refunds/policy.py")
    repository = read("backend/src/supportops/db/repositories/refunds.py")

    assert 'Literal["requested", "approved", "executed"]' in policy
    assert 'OPEN_STATUSES = ("requested", "approved", "executed")' in repository


def runbook_section() -> str:
    runbook = read("docs/runbook-azure-vm.md")
    start = runbook.index("### Migrations before merge")
    end = runbook.find("\n### ", start + 1)
    return runbook[start : end if end != -1 else None]


# AC33
def test_the_runbook_lists_both_phase_migrations_and_the_setup_step() -> None:
    section = runbook_section()

    assert "`0005`" in section and "`0006`" in section
    assert "python -m supportops.graph.setup" in section
    assert "langgraph-checkpoint-postgres" in section, "the upgrade note"
    assert "rerun" in section.lower()


# AC33 (the VM needs the new script and the new variable before the merge)
def test_the_runbook_has_the_checkpoint_url_and_the_checked_deploy_script() -> None:
    section = runbook_section()

    assert "CHECKPOINT_DATABASE_URL" in section
    assert "`app.env`" in section
    assert "deploy/deploy.sh" in section
    assert section.count("sha256sum") >= 2, "hashed on the laptop and again on the VM"
    assert re.search(r"before the merge", section)


# AC33
def test_both_env_examples_have_the_checkpoint_url() -> None:
    assert "CHECKPOINT_DATABASE_URL=" in read(".env.example")
    assert "CHECKPOINT_DATABASE_URL=" in read("deploy/app.env.example")
