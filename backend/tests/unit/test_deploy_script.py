"""deploy/deploy.sh, run by bash against stub `docker` and `curl` commands (spec 05).

Security-critical (R14, R17): the forced SSH command runs this script with whatever the client
sent, so it must refuse anything but a 40-character lowercase hex SHA, and refuse a secrets file
that holds the owner database URL, before it calls docker at all.

Each test builds a temp DEPLOY_DIR (the Compose project's .env, state/) and a secrets file, puts
the stubs first on PATH, and runs the script from a different directory, as the forced command
does (it starts in the deploy user's home). The stubs append "<working dir>\t<argv>" to STUB_LOG.
"""

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from support.bash import find_bash

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "deploy" / "deploy.sh"
APP_ENV_EXAMPLE = REPO_ROOT / "deploy" / "app.env.example"

IMAGE_REPO = "ghcr.io/owner/supportops"
SHA_OLD = "1" * 40
SHA_NEW = "a" * 40
SHA_OTHER = "2" * 40

# Exit codes (deploy.sh usage header).
EXIT_BAD_SHA = 2
EXIT_REFUSED = 3
EXIT_PULL_FAILED = 4
EXIT_ROLLED_BACK = 5
EXIT_NOT_RECOVERED = 6
EXIT_LOCKED = 7

# A valid secrets file: all single-quoted, with a commented-out owner URL that must be ignored.
VALID_APP_ENV = """\
# Production secrets (test copy)
# DATABASE_URL=postgresql+psycopg://owner:commented-out@host/db
APP_ENV='production'
APP_DATABASE_URL='postgresql+psycopg://supportops_app:pw@db.example.test/supportops'
CHECKPOINT_DATABASE_URL='postgresql+psycopg://supportops_app:pw@direct.example.test/supportops'
JWT_SECRET='jwt-secret-for-tests-0123456789abcdef'
IP_HASH_SECRET='ip-hash-secret-for-tests-0123456789'
GROQ_API_KEY='groq-test'
TRUSTED_PROXY_COUNT='1'
WORKER_POLL_SECONDS='600'
SPIKE_ENABLED='false'
CORS_ORIGINS='[]'
"""

# Logs where it ran and what it was asked, then answers like docker would for the script's calls.
# The SHA of the running app container is kept in $STUB_RUNNING: only a successful
# `compose up -d app` changes it, so a failed `up` leaves the old container running, as on a VM.
#   STUB_PULL_EXIT        exit code of `docker pull`
#   STUB_UP_FAIL_SHA      `compose up -d app` fails when .env names this SHA
#   STUB_UNHEALTHY_SHA    the health probe fails while this SHA runs
#   STUB_WRONG_IMAGE_SHA  `inspect` reports a different image while this SHA runs
#   STUB_IMAGES           what `docker image ls` prints (space-separated)
STUB_DOCKER = r"""#!/usr/bin/env bash
here=$(pwd -W 2>/dev/null || pwd)
printf '%s\tdocker %s\n' "$here" "$*" >> "$STUB_LOG"
env_value() { sed -n "s/^$1=//p" "$DEPLOY_DIR/.env" | tail -n 1; }
running() { cat "$STUB_RUNNING" 2>/dev/null || true; }
case "$1" in
  pull) exit "${STUB_PULL_EXIT:-0}" ;;
  inspect)
    sha=$(running)
    if [ -n "${STUB_WRONG_IMAGE_SHA:-}" ] && [ "$sha" = "$STUB_WRONG_IMAGE_SHA" ]; then
      echo "$(env_value IMAGE_REPO):wrong-image"
    else
      echo "$(env_value IMAGE_REPO):$sha"
    fi ;;
  image)
    if [ "$2" = ls ]; then printf '%s\n' ${STUB_IMAGES:-}; fi ;;
  compose)
    case " $* " in
      *" up -d app "*)
        sha=$(env_value APP_SHA)
        if [ -n "${STUB_UP_FAIL_SHA:-}" ] && [ "$sha" = "$STUB_UP_FAIL_SHA" ]; then exit 1; fi
        printf '%s' "$sha" > "$STUB_RUNNING" ;;
      *" exec "*)
        sha=$(running)
        if [ -n "${STUB_UNHEALTHY_SHA:-}" ] && [ "$sha" = "$STUB_UNHEALTHY_SHA" ]; then
          echo '{"status": "ok", "db": "error"}'; exit 1
        fi
        echo '{"status": "ok", "db": "ok"}' ;;
      *" ps "*) echo stub-app ;;
    esac ;;
esac
exit 0
"""

# The script must never check the public URL; any call is logged and fails.
STUB_CURL = r"""#!/usr/bin/env bash
here=$(pwd -W 2>/dev/null || pwd)
printf '%s\tcurl %s\n' "$here" "$*" >> "$STUB_LOG"
exit 1
"""


@pytest.fixture(scope="module")
def bash() -> str:
    path = find_bash()
    if path is None:
        pytest.skip("bash not available")
    return path


@dataclass
class Run:
    returncode: int
    output: str
    calls: list[tuple[str, str]]  # (working dir, "docker ..." / "curl ...")

    def commands(self) -> list[str]:
        return [command for _, command in self.calls]

    def called(self, fragment: str) -> bool:
        return any(fragment in command for command in self.commands())


@dataclass
class Deploy:
    """A temp VM layout: DEPLOY_DIR with .env and state/, a secrets file, and the stubs."""

    bash: str
    root: Path
    deploy_dir: Path = field(init=False)
    app_env: Path = field(init=False)
    home: Path = field(init=False)
    bin_dir: Path = field(init=False)
    log: Path = field(init=False)

    def __post_init__(self) -> None:
        self.deploy_dir = self.root / "opt-supportops"
        self.home = self.root / "home-deploy"
        self.bin_dir = self.root / "bin"
        self.app_env = self.root / "etc-supportops" / "app.env"
        self.log = self.root / "stub.log"
        self.running = self.root / "stub-running-sha"
        for directory in (self.deploy_dir, self.home, self.bin_dir, self.app_env.parent):
            directory.mkdir(parents=True)
        for name, body in (("docker", STUB_DOCKER), ("curl", STUB_CURL)):
            stub = self.bin_dir / name
            stub.write_bytes(body.encode("utf-8"))  # LF endings
            stub.chmod(0o755)
        self.log.write_bytes(b"")
        self.write_compose_env(app_sha="")
        self.write_app_env(VALID_APP_ENV)

    def write_compose_env(self, app_sha: str, extra: str = "", repo: str = IMAGE_REPO) -> None:
        text = f"SITE_DOMAIN=example.test\nIMAGE_REPO={repo}\nAPP_SHA={app_sha}\n{extra}"
        (self.deploy_dir / ".env").write_bytes(text.encode("utf-8"))

    def write_app_env(self, text: str) -> None:
        self.app_env.write_bytes(text.encode("utf-8"))

    def set_state(self, current: str | None = None, previous: str | None = None) -> None:
        state = self.deploy_dir / "state"
        state.mkdir(exist_ok=True)
        for name, value in (("current", current), ("previous", previous)):
            if value is not None:
                (state / name).write_bytes(f"{value}\n".encode())

    def state(self, name: str) -> str | None:
        path = self.deploy_dir / "state" / name
        return path.read_text(encoding="utf-8").strip() if path.exists() else None

    def run(
        self,
        *args: str,
        ssh_command: str | None = None,
        env: dict[str, str] | None = None,
    ) -> Run:
        full_env = {
            key: value for key, value in os.environ.items() if key != "SSH_ORIGINAL_COMMAND"
        }
        full_env.update(
            {
                "PATH": f"{self.bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
                "DEPLOY_DIR": self.deploy_dir.as_posix(),
                "APP_ENV_FILE": self.app_env.as_posix(),
                "STUB_LOG": self.log.as_posix(),
                "STUB_RUNNING": self.running.as_posix(),
                "HEALTH_TIMEOUT_SECONDS": "2",
                "HEALTH_INTERVAL_SECONDS": "1",
            }
        )
        if ssh_command is not None:
            full_env["SSH_ORIGINAL_COMMAND"] = ssh_command
        full_env.update(env or {})
        result = subprocess.run(  # noqa: S603 - fixed argv: bash + the repo's deploy script
            [self.bash, SCRIPT.as_posix(), *args],
            cwd=self.home,
            env=full_env,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        calls = []
        for line in self.log.read_text(encoding="utf-8").splitlines():
            where, _, command = line.partition("\t")
            calls.append((where, command))
        return Run(result.returncode, result.stdout + result.stderr, calls)


@pytest.fixture
def deploy(bash: str, tmp_path: Path) -> Deploy:
    return Deploy(bash=bash, root=tmp_path)


# ---------- SHA input (R17, AC17) ----------

BAD_SHAS = {
    "too-short": "abc",
    "39-chars": "a" * 39,
    "41-chars": "a" * 41,
    "upper-case": "A" * 40,
    "injection": f"{SHA_NEW}; rm -rf /",
    "trailing-newline": f"{SHA_NEW}\n",
    "shell-command": "id",
    "empty": "",
}


@pytest.mark.parametrize("value", BAD_SHAS.values(), ids=BAD_SHAS.keys())
def test_bad_sha_over_ssh_exits_2_before_any_docker_call(deploy: Deploy, value: str) -> None:
    run = deploy.run(ssh_command=value)

    assert run.returncode == EXIT_BAD_SHA, run.output
    assert run.calls == []
    # The input is never echoed: it may be anything a client sent.
    if value.strip():
        assert value.strip() not in run.output


# Not the trailing newline: Windows drops it while building the command line, so bash would
# get a valid SHA. The SSH test above covers it (an environment variable keeps the newline).
ARGUMENT_BAD_SHAS = {name: value for name, value in BAD_SHAS.items() if name != "trailing-newline"}


@pytest.mark.parametrize("value", ARGUMENT_BAD_SHAS.values(), ids=ARGUMENT_BAD_SHAS.keys())
def test_bad_sha_as_argument_exits_2_before_any_docker_call(deploy: Deploy, value: str) -> None:
    run = deploy.run(value)

    assert run.returncode == EXIT_BAD_SHA, run.output
    assert run.calls == []


def test_no_sha_at_all_exits_2(deploy: Deploy) -> None:
    run = deploy.run()

    assert run.returncode == EXIT_BAD_SHA, run.output
    assert run.calls == []


def test_ssh_command_wins_over_the_argument(deploy: Deploy) -> None:
    # The forced command passes no arguments; a set SSH_ORIGINAL_COMMAND is the only input.
    run = deploy.run(SHA_NEW, ssh_command="abc")

    assert run.returncode == EXIT_BAD_SHA, run.output
    assert run.calls == []


# ---------- Secrets file (R14, AC14) ----------

FORBIDDEN_KEYS = [
    "DATABASE_URL",
    "TEST_DATABASE_URL",
    "TEST_APP_DATABASE_URL",
    "SEED_ADMIN_PASSWORD",
]
SECRET_VALUE = "postgres://owner:do-not-print@db.example.test/x"  # noqa: S105 - test value


def assert_refused_before_docker(run: Run) -> None:
    assert run.returncode == EXIT_REFUSED, run.output
    assert not run.called("pull")
    assert not run.called("compose up")
    # Step 5 runs before any docker call.
    assert run.calls == []
    assert SECRET_VALUE not in run.output
    assert "do-not-print" not in run.output


@pytest.mark.parametrize("key", FORBIDDEN_KEYS)
@pytest.mark.parametrize(
    "quote", ["", "'", '"'], ids=["unquoted", "single-quoted", "double-quoted"]
)
def test_forbidden_key_is_refused(deploy: Deploy, key: str, quote: str) -> None:
    deploy.write_app_env(f"{VALID_APP_ENV}{key}={quote}{SECRET_VALUE}{quote}\n")

    run = deploy.run(SHA_NEW)

    assert_refused_before_docker(run)
    assert key in run.output  # key names are printed, values never


@pytest.mark.parametrize(
    "line",
    [
        f"database_url='{SECRET_VALUE}'",
        f"export DATABASE_URL='{SECRET_VALUE}'",
        f"   DATABASE_URL='{SECRET_VALUE}'",
        f"Test_App_Database_Url='{SECRET_VALUE}'",
    ],
    ids=["lower-case", "export-prefix", "leading-spaces", "mixed-case-test-url"],
)
def test_forbidden_key_in_other_spellings_is_refused(deploy: Deploy, line: str) -> None:
    deploy.write_app_env(f"{VALID_APP_ENV}{line}\n")

    assert_refused_before_docker(deploy.run(SHA_NEW))


def without(text: str, key: str) -> str:
    return "".join(
        line for line in text.splitlines(keepends=True) if not line.startswith(f"{key}=")
    )


@pytest.mark.parametrize(
    "app_env",
    [
        without(VALID_APP_ENV, "TRUSTED_PROXY_COUNT"),
        VALID_APP_ENV.replace("TRUSTED_PROXY_COUNT='1'", "TRUSTED_PROXY_COUNT='2'"),
        VALID_APP_ENV + "TRUSTED_PROXY_COUNT='0'\n",  # the last occurrence wins, as in Compose
        without(VALID_APP_ENV, "JWT_SECRET"),
        VALID_APP_ENV.replace(
            "JWT_SECRET='jwt-secret-for-tests-0123456789abcdef'", "JWT_SECRET=''"
        ),
        without(VALID_APP_ENV, "IP_HASH_SECRET"),
        without(VALID_APP_ENV, "APP_DATABASE_URL"),
        without(VALID_APP_ENV, "CHECKPOINT_DATABASE_URL"),
        VALID_APP_ENV.replace("SPIKE_ENABLED='false'", "SPIKE_ENABLED='true'"),
        without(VALID_APP_ENV, "SPIKE_ENABLED"),
    ],
    ids=[
        "no-trusted-proxy-count",
        "trusted-proxy-count-2",
        "trusted-proxy-count-overridden-later",
        "no-jwt-secret",
        "empty-jwt-secret",
        "no-ip-hash-secret",
        "no-app-database-url",
        "no-checkpoint-database-url",
        "spike-enabled",
        "no-spike-enabled",
    ],
)
def test_missing_or_wrong_required_key_is_refused(deploy: Deploy, app_env: str) -> None:
    deploy.write_app_env(app_env)

    assert_refused_before_docker(deploy.run(SHA_NEW))


@pytest.mark.parametrize(
    ("key", "line"),
    [
        ("GROQ_API_KEY", "GROQ_API_KEY='REPLACE_ME'"),
        ("GOOGLE_API_KEY", "GOOGLE_API_KEY=REPLACE_ME"),
        ("APP_DATABASE_URL", "APP_DATABASE_URL='postgresql+psycopg://u:p@REPLACE_ME_HOST/db'"),
    ],
    ids=["single-quoted", "unquoted", "inside-a-value"],
)
def test_value_still_holding_the_placeholder_is_refused(
    deploy: Deploy, key: str, line: str
) -> None:
    # A forgotten chat key would deploy as healthy (/health doesn't call the LLM) and chat would
    # fail for every visitor.
    deploy.write_app_env(f"{VALID_APP_ENV}{line}\n")

    run = deploy.run(SHA_NEW)

    assert run.returncode == EXIT_REFUSED, run.output
    assert run.calls == []
    assert key in run.output
    assert "u:p@" not in run.output  # key names only, never values


def test_unfilled_committed_example_is_refused_naming_every_key(deploy: Deploy) -> None:
    deploy.write_app_env(APP_ENV_EXAMPLE.read_text(encoding="utf-8"))

    run = deploy.run(SHA_NEW)

    assert run.returncode == EXIT_REFUSED, run.output
    assert run.calls == []
    for key in (
        "APP_DATABASE_URL",
        "CHECKPOINT_DATABASE_URL",
        "JWT_SECRET",
        "IP_HASH_SECRET",
        "GROQ_API_KEY",
    ):
        assert key in run.output


def test_missing_secrets_file_is_refused(deploy: Deploy) -> None:
    deploy.app_env.unlink()

    assert_refused_before_docker(deploy.run(SHA_NEW))


# ---------- Compose .env (R13) ----------


def test_extra_key_in_compose_env_is_refused(deploy: Deploy) -> None:
    deploy.write_compose_env(app_sha="", extra=f"JWT_SECRET={SECRET_VALUE}\n")

    run = deploy.run(SHA_NEW)

    assert_refused_before_docker(run)
    assert "JWT_SECRET" in run.output


@pytest.mark.parametrize(
    "repo",
    [
        "docker.io/owner/supportops",
        "ghcr.io/owner/other",
        "ghcr.io/Owner/supportops",
        "ghcr.io/owner/supportops/extra",
        "",
    ],
)
def test_image_repo_outside_ghcr_supportops_is_refused(deploy: Deploy, repo: str) -> None:
    deploy.write_compose_env(app_sha="", repo=repo)

    run = deploy.run(SHA_NEW)

    assert run.returncode == EXIT_REFUSED, run.output
    assert run.calls == []


# CR2: Compose interpolates ${SITE_DOMAIN:?} for every call, so without it each docker compose
# call fails and the run would end in a misleading exit 6 while the old app still serves.
@pytest.mark.parametrize(
    "site_domain_line",
    ["", "SITE_DOMAIN=\n", "SITE_DOMAIN=''\n", "SITE_DOMAIN=   \n"],
    ids=["missing", "empty", "empty-single-quoted", "blank"],
)
def test_missing_or_empty_site_domain_is_refused(deploy: Deploy, site_domain_line: str) -> None:
    text = f"{site_domain_line}IMAGE_REPO={IMAGE_REPO}\nAPP_SHA=\n"
    (deploy.deploy_dir / ".env").write_bytes(text.encode("utf-8"))

    run = deploy.run(SHA_NEW)

    assert run.returncode == EXIT_REFUSED, run.output
    assert run.calls == []
    assert "SITE_DOMAIN" in run.output


# ---------- Files that must pass the check ----------


def assert_passed_the_checks(run: Run) -> None:
    # With healthy stubs, a file that passes the checks deploys all the way.
    assert run.returncode == 0, run.output
    assert "refused" not in run.output


def test_valid_single_quoted_file_with_commented_owner_url_passes(deploy: Deploy) -> None:
    assert_passed_the_checks(deploy.run(SHA_NEW))


def test_valid_unquoted_and_double_quoted_values_pass(deploy: Deploy) -> None:
    text = VALID_APP_ENV.replace("TRUSTED_PROXY_COUNT='1'", "TRUSTED_PROXY_COUNT=1 # one hop")
    text = text.replace("SPIKE_ENABLED='false'", 'SPIKE_ENABLED="False"')
    deploy.write_app_env(text)

    assert_passed_the_checks(deploy.run(SHA_NEW))


def test_committed_example_with_placeholders_filled_passes(deploy: Deploy) -> None:
    text = APP_ENV_EXAMPLE.read_text(encoding="utf-8").replace("REPLACE_ME", "filled-for-test")
    deploy.write_app_env(text)

    assert_passed_the_checks(deploy.run(SHA_NEW))


def test_committed_compose_env_example_passes(deploy: Deploy) -> None:
    example = (REPO_ROOT / "deploy" / "compose.env.example").read_text(encoding="utf-8")
    (deploy.deploy_dir / ".env").write_bytes(example.encode("utf-8"))

    assert_passed_the_checks(deploy.run(SHA_NEW))


# ---------- Lock ----------


def test_held_lock_exits_7_and_leaves_the_lock(deploy: Deploy) -> None:
    lock = deploy.deploy_dir / "deploy.lock"
    lock.mkdir()

    run = deploy.run(SHA_NEW)

    assert run.returncode == EXIT_LOCKED, run.output
    assert run.calls == []
    assert lock.is_dir(), "the lock belongs to the other deploy and must stay"


def test_lock_is_removed_after_a_refused_run(deploy: Deploy) -> None:
    deploy.write_app_env(without(VALID_APP_ENV, "JWT_SECRET"))

    run = deploy.run(SHA_NEW)

    assert run.returncode == EXIT_REFUSED, run.output
    assert not (deploy.deploy_dir / "deploy.lock").exists()


# ---------- Deploy flow (R18, R20, R25; AC18, AC20) ----------


def compose_env_sha(deploy: Deploy) -> str:
    text = (deploy.deploy_dir / ".env").read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line.startswith("APP_SHA=")][-1].split("=", 1)[1]


def deployed_before(deploy: Deploy, current: str = SHA_OLD, previous: str = SHA_OTHER) -> None:
    """A VM that already runs `current`, with `previous` recorded before it."""
    deploy.write_compose_env(app_sha=current)
    deploy.set_state(current=current, previous=previous)
    deploy.running.write_bytes(current.encode())


def compose_ups(run: Run) -> list[str]:
    return [c for c in run.commands() if c.startswith("docker compose") and " up " in f"{c} "]


def test_failed_pull_exits_4_and_changes_nothing(deploy: Deploy) -> None:
    deployed_before(deploy)

    run = deploy.run(SHA_NEW, env={"STUB_PULL_EXIT": "1"})

    assert run.returncode == EXIT_PULL_FAILED, run.output
    assert run.called(f"pull {IMAGE_REPO}:{SHA_NEW}")
    assert compose_ups(run) == []
    assert compose_env_sha(deploy) == SHA_OLD
    assert deploy.state("current") == SHA_OLD


def test_healthy_deploy_records_the_new_sha_and_exits_0(deploy: Deploy) -> None:
    deployed_before(deploy)

    run = deploy.run(SHA_NEW)

    assert run.returncode == 0, run.output
    assert f"deployed {SHA_NEW}" in run.output
    assert compose_env_sha(deploy) == SHA_NEW
    assert deploy.state("current") == SHA_NEW
    assert deploy.state("previous") == SHA_OLD
    assert any(c.endswith("up -d app") for c in compose_ups(run)), run.commands()
    assert any(c.endswith("up -d caddy") for c in compose_ups(run)), run.commands()
    assert not (deploy.deploy_dir / "deploy.lock").exists()


def test_first_deploy_has_no_previous(deploy: Deploy) -> None:
    run = deploy.run(SHA_NEW)

    assert run.returncode == 0, run.output
    assert deploy.state("current") == SHA_NEW
    assert deploy.state("previous") is None


def test_unhealthy_new_sha_rolls_back_to_the_previous_one(deploy: Deploy) -> None:
    deployed_before(deploy)

    run = deploy.run(SHA_NEW, env={"STUB_UNHEALTHY_SHA": SHA_NEW})

    assert run.returncode == EXIT_ROLLED_BACK, run.output
    assert f"rolled back to {SHA_OLD}" in run.output
    assert len([c for c in compose_ups(run) if c.endswith("up -d app")]) == 2
    assert compose_env_sha(deploy) == SHA_OLD
    # The state files still name the last good deploy.
    assert deploy.state("current") == SHA_OLD
    assert deploy.state("previous") == SHA_OTHER


def test_wrong_running_image_rolls_back(deploy: Deploy) -> None:
    deployed_before(deploy)

    run = deploy.run(SHA_NEW, env={"STUB_WRONG_IMAGE_SHA": SHA_NEW})

    assert run.returncode == EXIT_ROLLED_BACK, run.output
    assert f"rolled back to {SHA_OLD}" in run.output
    assert compose_env_sha(deploy) == SHA_OLD
    assert deploy.state("current") == SHA_OLD


def test_rollback_that_is_unhealthy_too_exits_6(deploy: Deploy) -> None:
    deployed_before(deploy)
    # The new SHA answers health but runs the wrong image; the previous SHA is unhealthy.
    env = {"STUB_WRONG_IMAGE_SHA": SHA_NEW, "STUB_UNHEALTHY_SHA": SHA_OLD}

    run = deploy.run(SHA_NEW, env=env)

    assert run.returncode == EXIT_NOT_RECOVERED, run.output
    assert f"rollback to {SHA_OLD} also unhealthy" in run.output
    assert not any(" down" in c or " rm" in c for c in run.commands()), run.commands()
    assert deploy.state("current") == SHA_OLD
    assert deploy.state("previous") == SHA_OTHER


def test_rollback_whose_compose_up_fails_exits_6_not_rolled_back(deploy: Deploy) -> None:
    deployed_before(deploy)
    # The new SHA answers health but runs the wrong image. The rollback's `compose up` fails, so
    # the new container is still running and still healthy: health alone would call that a
    # successful rollback.
    env = {"STUB_WRONG_IMAGE_SHA": SHA_NEW, "STUB_UP_FAIL_SHA": SHA_OLD}

    run = deploy.run(SHA_NEW, env=env)

    assert run.returncode == EXIT_NOT_RECOVERED, run.output
    assert "rolled back to" not in run.output
    assert f"rollback to {SHA_OLD} also unhealthy" in run.output
    assert deploy.state("current") == SHA_OLD
    assert deploy.state("previous") == SHA_OTHER


def test_unhealthy_first_deploy_exits_6_and_leaves_the_app(deploy: Deploy) -> None:
    run = deploy.run(SHA_NEW, env={"STUB_UNHEALTHY_SHA": SHA_NEW})

    assert run.returncode == EXIT_NOT_RECOVERED, run.output
    assert not any(" down" in c or " rm" in c for c in run.commands()), run.commands()
    assert deploy.state("current") is None


def test_unhealthy_redeploy_of_the_current_sha_exits_6_without_a_rollback(deploy: Deploy) -> None:
    # CR3: rolling back to the SHA that just failed would only repeat the failure.
    deployed_before(deploy, current=SHA_NEW, previous=SHA_OLD)

    run = deploy.run(SHA_NEW, env={"STUB_UNHEALTHY_SHA": SHA_NEW})

    assert run.returncode == EXIT_NOT_RECOVERED, run.output
    assert "rolled back" not in run.output
    assert "rolling back" not in run.output
    assert len([c for c in compose_ups(run) if c.endswith("up -d app")]) == 1
    assert compose_env_sha(deploy) == SHA_NEW
    assert deploy.state("current") == SHA_NEW
    assert deploy.state("previous") == SHA_OLD


def test_failed_compose_up_for_a_new_sha_rolls_back_never_reports_deployed(
    deploy: Deploy,
) -> None:
    # CR3: the failed `up` leaves the old container running, and it answers /health; only the
    # image check stops a false "deployed".
    deployed_before(deploy)

    run = deploy.run(SHA_NEW, env={"STUB_UP_FAIL_SHA": SHA_NEW})

    assert run.returncode == EXIT_ROLLED_BACK, run.output
    assert f"deployed {SHA_NEW}" not in run.output
    assert f"rolled back to {SHA_OLD}" in run.output
    assert compose_env_sha(deploy) == SHA_OLD
    assert deploy.state("current") == SHA_OLD
    assert deploy.state("previous") == SHA_OTHER
    assert not any(c.endswith("up -d caddy") for c in compose_ups(run)), run.commands()


def test_health_is_probed_inside_the_container_never_the_public_url(deploy: Deploy) -> None:
    deployed_before(deploy)

    run = deploy.run(SHA_NEW)

    probes = [c for c in run.commands() if " exec " in c]
    assert probes, run.commands()
    assert all(c.startswith("docker compose") and " exec -T app " in c for c in probes), probes
    assert not any(c.startswith("curl") for c in run.commands())


def test_redeploying_the_current_sha_keeps_previous(deploy: Deploy) -> None:
    deployed_before(deploy, current=SHA_NEW, previous=SHA_OLD)

    run = deploy.run(SHA_NEW)

    assert run.returncode == 0, run.output
    assert deploy.state("current") == SHA_NEW
    assert deploy.state("previous") == SHA_OLD


def test_prune_removes_every_tag_except_current_and_previous(deploy: Deploy) -> None:
    deployed_before(deploy)
    images = [f"{IMAGE_REPO}:{sha}" for sha in (SHA_OLD, SHA_NEW, SHA_OTHER, "3" * 40)]
    images.append("caddy:2.11.9")  # another repository: never touched

    run = deploy.run(SHA_NEW, env={"STUB_IMAGES": " ".join(images)})

    assert run.returncode == 0, run.output
    removed = [c for c in run.commands() if c.startswith("docker image rm")]
    assert sorted(removed) == sorted(
        f"docker image rm {IMAGE_REPO}:{sha}" for sha in (SHA_OTHER, "3" * 40)
    ), run.commands()


def test_every_compose_call_runs_in_the_deploy_dir(deploy: Deploy) -> None:
    deployed_before(deploy)

    run = deploy.run(SHA_NEW, env={"STUB_UNHEALTHY_SHA": SHA_NEW})

    compose_calls = [(where, c) for where, c in run.calls if c.startswith("docker compose")]
    assert compose_calls
    for where, command in compose_calls:
        assert os.path.samefile(where, deploy.deploy_dir), (where, command)
