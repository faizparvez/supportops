"""Repository acceptance for the Azure VM deploy (spec 05).

These read committed files only: the VM deploy files, the workflow and the docs. What runs on
the VM is checked by the deploy-script tests (test_deploy_script.py) and by the runbook.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
DEPLOY = REPO_ROOT / "deploy"
APP_ENV_EXAMPLE = DEPLOY / "app.env.example"
COMPOSE_ENV_EXAMPLE = DEPLOY / "compose.env.example"

# R13: every key the production secrets file must set.
R13_KEYS = {
    "APP_ENV",
    "APP_DATABASE_URL",
    "CHECKPOINT_DATABASE_URL",  # spec 06: the graph runner's pool, same role, direct host
    "JWT_SECRET",
    "IP_HASH_SECRET",
    "GROQ_API_KEY",
    "GOOGLE_API_KEY",
    "TRUSTED_PROXY_COUNT",
    "WORKER_POLL_SECONDS",
    "SPIKE_ENABLED",
    "CORS_ORIGINS",
    "ONNX_THREADS",
}


def tracked_files() -> list[str]:
    git = shutil.which("git")
    if git is None:
        pytest.skip("git not available")
    result = subprocess.run(  # noqa: S603 - fixed argv
        [git, "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, check=True
    )
    return [p for p in result.stdout.decode("utf-8").split("\0") if p]


def env_lines(path: Path) -> list[tuple[str, str]]:
    """(key, raw value) for each assignment line; comments and blank lines skipped."""
    pairs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, _, value = stripped.partition("=")
        pairs.append((key, value))
    return pairs


# AC13: no real env file is tracked anywhere, only examples.
def test_no_real_env_file_is_tracked() -> None:
    real = [
        rel
        for rel in tracked_files()
        if (Path(rel).name.startswith(".env") or rel.endswith(".env"))
        and not rel.endswith(".example")
    ]

    assert real == [], real


# AC13: the committed VM example holds only placeholders.
def test_app_env_example_has_no_real_credentials() -> None:
    text = APP_ENV_EXAMPLE.read_text(encoding="utf-8")

    assert not re.search(r"neon\.tech|gsk_|AIza", text)


# AC13 / R13: single quotes, so Compose takes `$` in a secret literally.
def test_app_env_example_values_are_all_single_quoted() -> None:
    pairs = env_lines(APP_ENV_EXAMPLE)

    assert pairs
    for key, value in pairs:
        assert re.fullmatch(r"'[^']*'", value), f"{key} is not single-quoted"


# R13: the example lists every production key, and none the deploy script refuses (R14).
def test_app_env_example_sets_every_r13_key_and_no_forbidden_one() -> None:
    keys = {key for key, _ in env_lines(APP_ENV_EXAMPLE)}

    assert keys == R13_KEYS
    assert not any(
        re.fullmatch(r"DATABASE_URL|TEST_.*DATABASE_URL|SEED_ADMIN_PASSWORD", k) for k in keys
    )


# R13: the non-secret Compose values are exactly these three.
def test_compose_env_example_holds_exactly_the_three_non_secret_keys() -> None:
    keys = [key for key, _ in env_lines(COMPOSE_ENV_EXAMPLE)]

    assert sorted(keys) == ["APP_SHA", "IMAGE_REPO", "SITE_DOMAIN"]


# ---------- CI deploy job (AC15, AC16, AC21 static part; R15, R16, R19, R21, R22) ----------

CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"
DEPLOY_SETTINGS = (
    "DEPLOY_SSH_KEY",
    "DEPLOY_KNOWN_HOSTS",
    "DEPLOY_HOST",
    "DEPLOY_USER",
    "PUBLIC_BASE_URL",
)


def ci() -> str:
    return CI_YML.read_text(encoding="utf-8")


def ci_job(name: str) -> str:
    """The text of one job in ci.yml (from `  <name>:` to the next two-space-indented key)."""
    match = re.search(rf"^  {name}:\n(.*?)(?=^  \S|\Z)", ci(), flags=re.MULTILINE | re.DOTALL)
    assert match, f"job {name!r} not found in ci.yml"
    return match.group(1)


def steps(job_text: str) -> list[str]:
    """Each step of a job as text, split on the `      - ` lines that start a step."""
    body = job_text.split("\n    steps:\n", 1)[1]
    chunks = re.split(r"^      - ", body, flags=re.MULTILINE)
    # The text before the first `- ` holds only comments; it is not a step.
    return [
        c
        for c in chunks
        if any(ln.strip() and not ln.strip().startswith("#") for ln in c.splitlines())
    ]


def joined(text: str) -> str:
    """Shell text with `\\`-newline continuations joined, so one command is one line."""
    return re.sub(r"\\\n\s*", " ", text)


def run_blocks(text: str) -> list[str]:
    """The body of every `run:` key (inline or block scalar) in a workflow."""
    blocks = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        match = re.match(r"^(\s*)(?:- )?run:\s*(.*)$", line)
        if not match:
            continue
        indent, inline = len(match.group(1)), match.group(2)
        if inline and inline not in {"|", ">-", ">", "|-"}:
            blocks.append(inline)
            continue
        body = []
        for following in lines[i + 1 :]:
            if following.strip() and len(following) - len(following.lstrip()) <= indent:
                break
            body.append(following)
        blocks.append("\n".join(body))
    return blocks


# AC15 (R15): after every job, only on a push to main.
def test_deploy_job_runs_after_every_job_on_main_push() -> None:
    deploy = ci_job("deploy")

    needs = re.search(r"^    needs:\s*\[([^\]]*)\]", deploy, flags=re.MULTILINE)
    assert needs
    assert {n.strip() for n in needs.group(1).split(",")} == {"backend", "frontend", "image"}
    assert re.search(
        r"^    if: github\.event_name == 'push' && github\.ref == 'refs/heads/main'\s*$",
        deploy,
        flags=re.MULTILINE,
    )


# AC15 (R15): a newer push queues behind a running deploy instead of killing it.
def test_deploy_job_has_its_own_non_cancelling_concurrency_group() -> None:
    block = re.search(r"^    concurrency:\n((?:      .*\n)+)", ci_job("deploy"), flags=re.MULTILINE)

    assert block, "the deploy job has no concurrency block"
    assert re.search(r"^\s+group:\s*deploy-production\s*$", block.group(1), flags=re.MULTILINE)
    assert re.search(r"^\s+cancel-in-progress:\s*false\s*$", block.group(1), flags=re.MULTILINE)


# SR1: the deploy secrets are secrets of the `production` environment, which only `main` may
# use; the `if:` above lives in the workflow file, which any branch can change.
DEPLOY_SECRETS = ("DEPLOY_SSH_KEY", "DEPLOY_KNOWN_HOSTS", "DEPLOY_HOST")
DEPLOY_VARIABLES = ("DEPLOY_USER", "PUBLIC_BASE_URL")


def test_deploy_job_uses_the_production_environment() -> None:
    assert re.search(r"^    environment: production\s*$", ci_job("deploy"), flags=re.MULTILINE)


def test_deploy_secrets_are_read_only_by_the_deploy_job() -> None:
    outside = ci().replace(ci_job("deploy"), "")

    for name in DEPLOY_SECRETS:
        assert f"secrets.{name}" not in outside, name


def test_runbook_sets_deploy_secrets_on_the_production_environment() -> None:
    section = runbook_section("9. GitHub Actions settings")

    for name in DEPLOY_SECRETS:
        lines = [ln for ln in section.splitlines() if re.match(rf"gh secret set {name}\b", ln)]
        assert lines, name
        assert all("--env production" in ln for ln in lines), lines
    for name in DEPLOY_VARIABLES:
        lines = [ln for ln in section.splitlines() if re.match(rf"gh variable set {name}\b", ln)]
        assert lines, name
        assert all("--env" not in ln for ln in lines), lines
    # Only main may use the environment.
    assert "deployment-branch-policies" in section
    assert re.search(r"-f name=main\b", section)


def test_adr0025_names_the_production_environment() -> None:
    text = adr_0025()

    assert "`production` environment" in text
    assert "only `main`" in text


# AC15 (R15): the workflow-wide group never cancels a main run (and with it a deploy).
def test_workflow_concurrency_does_not_cancel_main() -> None:
    header = ci().split("\njobs:", 1)[0]

    assert re.search(
        r"^  cancel-in-progress: \$\{\{ github\.ref != 'refs/heads/main' \}\}\s*$",
        header,
        flags=re.MULTILINE,
    )


# AC16 (R16): unset settings give a warning that names them, and the job ends green.
def test_deploy_settings_step_warns_and_exits_0() -> None:
    settings = next(s for s in steps(ci_job("deploy")) if "id: settings" in s)

    for name in DEPLOY_SETTINGS:
        assert name in settings, f"the settings check does not read {name}"
    assert "::warning::Deploy skipped: not set:" in settings
    assert re.search(r"ready=false[^\n]*GITHUB_OUTPUT", settings)
    assert re.search(r"ready=true[^\n]*GITHUB_OUTPUT", settings)
    assert re.search(r"\bexit 0\b", settings)


# AC16 (R16): every step after the settings check runs only when they are all set.
def test_deploy_steps_after_the_settings_check_are_gated() -> None:
    later = steps(ci_job("deploy"))[1:]

    assert later
    for step in later:
        if "always()" in step:
            continue  # cleanup: rm -f of files that may not exist is harmless
        assert "steps.settings.outputs.ready == 'true'" in step, step.splitlines()[0]


# AC16 (R16): strict checking against the pinned line only, and the SHA is the only argument.
def test_deploy_ssh_pins_the_host_key_and_sends_only_the_sha() -> None:
    commands = [
        line.strip()
        for line in joined(ci_job("deploy")).splitlines()
        if re.match(r"\s*ssh\s", line)
    ]

    assert len(commands) == 1, commands
    ssh = commands[0].split("||", 1)[0].strip()  # `|| status=$?` only keeps the exit code
    assert "-o StrictHostKeyChecking=yes" in ssh
    assert re.search(r'-o UserKnownHostsFile="?\$RUNNER_TEMP/known_hosts"?', ssh)
    assert "-o BatchMode=yes" in ssh
    assert not re.search(r"\s-v+\b", ssh), "ssh -v would print the host and key details"
    assert ssh.endswith('"$GITHUB_SHA"'), ssh


# AC16 (R16): no trust-on-first-use anywhere in the workflow.
def test_ci_never_scans_or_skips_the_host_key() -> None:
    text = ci()

    assert "ssh-keyscan" not in text
    assert "StrictHostKeyChecking=no" not in text


# AC15 (R22): no host reads :latest, so CI never creates it.
def test_ci_creates_no_latest_tag() -> None:
    assert ":latest" not in ci()


# AC15 (R22)
def test_render_yaml_is_gone() -> None:
    assert not (REPO_ROOT / "render.yaml").exists()


# AC15 (R22): `grep -ri render .github/` finds nothing.
def test_github_dir_never_mentions_render() -> None:
    hits = [
        path.relative_to(REPO_ROOT).as_posix()
        for path in (REPO_ROOT / ".github").rglob("*")
        if path.is_file() and "render" in path.read_text(encoding="utf-8").lower()
    ]

    assert hits == []


# AC19 (R19): the public check goes through Caddy and needs 200 with "db":"ok".
def test_deploy_job_checks_the_public_health_url() -> None:
    step = next(s for s in steps(ci_job("deploy")) if "/health" in s)

    assert '"$PUBLIC_BASE_URL/health"' in step
    assert "%{http_code}" in step
    assert '"db":"ok"' in step
    assert " -k" not in step and "--insecure" not in step


# AC21 (R21): the key file is removed even when an earlier step failed.
def test_deploy_key_file_is_removed_in_an_always_step() -> None:
    cleanup = [s for s in steps(ci_job("deploy")) if re.search(r"if:\s*\$?\{?\{?\s*always\(\)", s)]

    assert len(cleanup) == 1
    assert re.search(r"rm -f[^\n]*\$RUNNER_TEMP/deploy_key", cleanup[0])


# AC21 (R21): the key is written under umask 077, never printed.
def test_deploy_key_is_written_private_and_never_echoed() -> None:
    deploy = ci_job("deploy")

    assert "umask 077" in deploy
    assert not re.search(r"echo[^\n]*DEPLOY_SSH_KEY", deploy)


# AC21 (R21): values reach a script only through env:, so the printed script holds none.
def test_secrets_and_vars_are_read_only_through_env() -> None:
    for block in run_blocks(ci()):
        assert not re.search(r"\$\{\{\s*(secrets|vars)\.", block), block

    deploy = ci_job("deploy")
    refs = [line for line in deploy.splitlines() if re.search(r"(secrets|vars)\.", line)]
    assert refs
    for line in refs:
        assert re.fullmatch(r"\s+[A-Z_]+: \$\{\{ (secrets|vars)\.[A-Z_]+ \}\}", line), line


# R21: least privilege; the job reads nothing from the repo and pushes nothing.
def test_deploy_job_has_read_only_permissions_and_no_checkout() -> None:
    deploy = ci_job("deploy")

    assert re.search(r"^    permissions:\n      contents: read\n", deploy, flags=re.MULTILINE)
    assert "packages: write" not in deploy
    assert "actions/checkout" not in deploy


# ---------- Runbook (AC25, AC29; R24, R25, R26) ----------

RUNBOOK = REPO_ROOT / "docs" / "runbook-azure-vm.md"


def runbook_section(heading: str) -> str:
    """One `### ` section of the runbook, up to the next heading of level 2 or 3."""
    text = RUNBOOK.read_text(encoding="utf-8")
    body = text.index(f"### {heading}\n") + len(f"### {heading}\n")
    end = re.search(r"^#{2,3} ", text[body:], flags=re.MULTILINE)
    return text[body : body + end.start()] if end else text[body:]


# AC25 (R26): migrations run from the laptop before merge, with the owner URL kept off screen.
def test_runbook_migrations_before_merge_has_the_procedure() -> None:
    section = runbook_section("Migrations before merge")

    assert 'read -rs -p "Owner URL of prod: " DATABASE_URL' in section
    assert "venv/Scripts/python -m alembic -c backend/alembic.ini upgrade head" in section
    assert re.search(r"keep the old code working", section, flags=re.IGNORECASE)
    assert section.index("read -rs") < section.index("upgrade head")


# AC25 (R26): prod's current revision is compared with the branch's head before merging.
def test_runbook_has_the_migration_head_check() -> None:
    section = runbook_section("Migrations before merge")

    assert "alembic -c backend/alembic.ini heads" in section
    assert "alembic -c backend/alembic.ini current" in section


# R24: the owner URL is typed into one laptop shell, never stored on the VM.
def test_runbook_production_database_uses_read_rs_and_the_app_role() -> None:
    section = runbook_section("Production database setup")

    assert "read -rs" in section
    assert "NOBYPASSRLS" in section
    assert "sudo grep -o '^[A-Z_]*DATABASE_URL=' /etc/supportops/app.env" in section


# R25: one command, through deploy.sh, with the recorded previous SHA.
def test_runbook_rollback_goes_through_deploy_sh() -> None:
    section = runbook_section("Manual rollback (R25)")

    assert (
        'sudo -u deploy bash /opt/supportops/deploy.sh "$(sudo -u deploy cat '
        '/opt/supportops/state/previous)"' in section
    )


# AC29 (R23): the copy command, the copy-by-hand rule and the hash comparison.
def test_runbook_copies_deploy_files_by_hand_and_checks_hashes() -> None:
    text = RUNBOOK.read_text(encoding="utf-8")

    assert (
        "scp -i ~/.ssh/<admin key> deploy/compose.yaml deploy/Caddyfile deploy/deploy.sh "
        "azureuser@<host>:~/"
    ) in text
    assert re.search(r"copy the new versions to the VM by hand", text)
    assert "sha256sum deploy/compose.yaml deploy/Caddyfile deploy/deploy.sh" in text
    assert "sha256sum compose.yaml Caddyfile deploy.sh" in text


# AC11 (R10): the health check never skips certificate validation and never uses HEAD.
def test_runbook_public_checks_validate_the_certificate() -> None:
    text = RUNBOOK.read_text(encoding="utf-8")

    assert "curl -sS -o /dev/null -w '%{http_code}\\n' \"$BASE/health\"" in text
    curl_lines = [line for line in text.splitlines() if line.lstrip().startswith("curl")]
    assert curl_lines
    for line in curl_lines:
        assert not re.search(r"\s(-k|--insecure|-I)\b", line), line


# ---------- ADRs (AC26, R27) ----------

ADR_DIR = REPO_ROOT / "docs" / "adr"
ADR_0023 = ADR_DIR / "0023-deployment-render-oracle.md"


def adr_0025() -> str:
    matches = sorted(ADR_DIR.glob("0025-*.md"))
    assert len(matches) == 1, matches
    return matches[0].read_text(encoding="utf-8")


# AC26
def test_adr0025_supersedes_the_0023_host_decision() -> None:
    assert "Supersedes: ADR-0023 (host decision)" in adr_0025()


# AC26 / R27: the ADR records size, region, architecture, cost guard and the pipeline.
def test_adr0025_records_host_cost_and_pipeline() -> None:
    text = adr_0025()

    for needle in (
        "Standard_B2als_v2",
        "India South Central",
        "linux/amd64",
        "Azure for Students",
        "$40",
        "50%, 75% and 100%",
        "never pay-as-you-go",
        "Oracle",
        "deploy.sh",
        "rollback",
        "state/current",
    ):
        assert needle.lower() in text.lower(), needle


# AC28 (R30): the measurements table has every column; filled after merge.
def test_adr0025_has_the_measurements_table() -> None:
    text = adr_0025()
    header = next(line for line in text.splitlines() if line.startswith("| Date and SHA"))

    for column in (
        "Chat turns",
        "memory.peak",
        "memory.current",
        "% of 2 GiB",
        "free -m",
        "Swap used",
        "OOMKilled",
        "RestartCount",
    ):
        assert column in header, column


# AC26: ADR-0023 gains a status line that names ADR-0025.
def test_adr0023_has_a_status_line_naming_0025() -> None:
    head = ADR_0023.read_text(encoding="utf-8").split("\n## ", 1)[0]

    assert re.search(r"^- \*\*Status[^\n]*ADR-0025", head, flags=re.MULTILINE)
    assert "- **Status:** Accepted (chosen by the author)" in head


# AC26
def test_adr_index_lists_0025() -> None:
    index = (ADR_DIR / "README.md").read_text(encoding="utf-8")

    assert re.search(r"^\| \[0025\]\(0025-[\w.-]+\.md\) \|", index, flags=re.MULTILINE)


# AC26: the planned arm64 build is gone with the Oracle plan.
def test_adr0022_no_longer_adds_arm64_with_an_oracle_switch() -> None:
    text = (ADR_DIR / "0022-ci-github-actions.md").read_text(encoding="utf-8")

    assert "`arm64` added with an Oracle switch" not in text


# ---------- README, roadmap, architecture, resume map (AC25, AC27; R24, R26, R28) ----------


def read(rel: str) -> str:
    return (REPO_ROOT / rel).read_text(encoding="utf-8")


def roadmap_section(prefix: str) -> str:
    """One `## ` section of the roadmap whose heading starts with prefix."""
    text = read("docs/02-roadmap.md")
    start = text.index(f"\n## {prefix}")
    end = text.find("\n## ", start + 1)
    return text[start:end] if end != -1 else text[start:]


# AC27: Render appears in the README only as ADR-0023's historical measurement.
def test_readme_names_render_only_as_history() -> None:
    text = read("README.md")

    assert "render.yaml" not in text
    assert "RENDER_DEPLOY_HOOK_URL" not in text
    for line in text.splitlines():
        if "Render" in line:
            assert "ADR-0023" in line, line


# AC27 (R28): the Deploy section describes the VM pipeline.
def test_readme_deploy_section_describes_the_vm_pipeline() -> None:
    text = read("README.md")
    deploy = text[text.index("## Deploy\n") : text.index("\n## ", text.index("## Deploy\n") + 1)]

    for needle in (
        "Azure VM",
        "docs/adr/0025-azure-vm-host.md",
        "docs/runbook-azure-vm.md",
        "deploy/deploy.sh",
        "Caddy",
    ):
        assert needle in deploy, needle


# R28 / R3: the dev URL includes the /app base.
def test_readme_dev_url_is_under_app() -> None:
    text = read("README.md")

    assert "http://localhost:5173/app/" in text
    assert "Open <http://localhost:5173>." not in text


# AC25 (R24, R26): the README links to the runbook's database and migration sections.
def test_readme_links_to_the_runbook_database_sections() -> None:
    text = read("README.md")

    assert "docs/runbook-azure-vm.md#production-database-setup" in text
    assert "docs/runbook-azure-vm.md#migrations-before-merge" in text
    production = text[text.index("## Production database setup") :]
    assert "CREATE ROLE" not in production, "the production steps live in the runbook only"


# AC27 (R28): the Oracle entry says this feature replaced it and the arm64 build dropped out.
def test_roadmap_oracle_entry_is_replaced_by_this_feature() -> None:
    section = roadmap_section("Oracle migration")
    note = next(line for line in section.splitlines() if line.startswith("- **Replaced"))

    assert "spec 05" in note
    assert "Azure VM" in note
    assert "amd64" in note
    assert re.search(r"`linux/arm64` build dropped out", note)
    assert "ADR-0025" in note


# AC27 (R28): M9 no longer plans a deploy on Render or Oracle.
def test_roadmap_m9_deploy_task_names_the_vm() -> None:
    m9 = roadmap_section("M9")

    assert "Render" not in m9
    assert "Oracle" not in m9
    assert "ADR-0025" in m9


# R28: the architecture's host label and risk row name the VM, not Render or Oracle.
def test_architecture_names_the_azure_vm_host() -> None:
    text = read("docs/01-architecture.md")

    assert 'subgraph API["FastAPI container (Azure VM' in text
    assert "Oracle VM after M2" not in text
    assert "**⚠ Render RAM**" not in text


# AC27 (R28): the resume map's deploy row points at the new files.
def test_resume_map_deploy_row_names_the_vm_files() -> None:
    row = next(
        line
        for line in read("docs/04-resume-map.md").splitlines()
        if line.startswith("| Containerised deploy")
    )

    for path in (
        "deploy/compose.yaml",
        "deploy/Caddyfile",
        "deploy/deploy.sh",
        "docs/adr/0025-azure-vm-host.md",
    ):
        assert path in row, path
    assert "render.yaml" not in row
