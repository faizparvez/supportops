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
