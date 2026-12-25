"""Acceptance gaps for spec 05 (Azure VM deploy): unit checks for criteria the /build tests left
without automated coverage. Plain-text and stub-free checks only: no Docker, no network, no VM.

Coverage added here. The rest is in test_spa.py, test_deploy_script.py,
test_azure_deploy_repo_acceptance.py and the CI image job (see validation.md):
AC1:  test_spa_stage_installs_from_the_lockfile_then_builds,
      test_runtime_copies_only_the_spa_build_output_outside_app,
      test_image_points_spa_dir_at_the_copied_build, test_python_stages_never_see_node_or_sources
AC3:  test_vite_base_is_app, test_check_spa_base_accepts_an_index_under_app,
      test_check_spa_base_rejects_a_url_outside_app, test_check_spa_base_fails_without_an_index
AC9:  test_image_defines_no_healthcheck, test_caddy_image_is_pinned_to_an_exact_version
AC10: test_runbook_manual_checks_cover_memory_and_listeners
AC11: test_caddyfile_adds_no_buffering_or_compression
AC12: test_caddyfile_trusts_no_proxy_and_never_rewrites_forwarded_for,
      test_forged_forwarded_for_values_count_as_one_ip,
      test_runbook_manual_checks_cover_the_forged_forwarded_for_logins
AC13: test_app_env_example_sets_the_r13_non_secret_values,
      test_runbook_secrets_file_is_600_and_single_quoted
AC15/R22: test_render_is_not_named_in_config_or_health_comments,
      test_2g_gate_is_not_called_a_stand_in
AC17: test_runbook_installs_the_deploy_key_restricted_to_deploy_sh
AC22: test_runbook_installs_docker_from_dockers_apt_repository,
      test_runbook_says_the_docker_group_is_root_equivalent,
      test_runbook_makes_a_persistent_2g_host_swap_file,
      test_runbook_checks_unattended_upgrades_and_reboot_required,
      test_runbook_turns_off_password_ssh_login,
      test_runbook_limits_the_security_group_to_22_80_443,
      test_runbook_says_docker_bypasses_ufw, test_runbook_makes_the_ip_static_with_an_a_record,
      test_runbook_pins_the_host_key_by_fingerprint, test_runbook_makes_the_ghcr_package_public,
      test_runbook_commands_are_bash_never_powershell
AC23: test_runbook_database_checks_include_orders_and_indexed_documents
AC28: test_runbook_measurements_read_peak_memory_and_oom_flag
AC30: test_runbook_rehearsal_deploys_the_m3_image_through_deploy_sh
R10:  test_caddyfile_reads_the_domain_from_the_environment
"""

import re
import subprocess
from pathlib import Path

import pytest
from fastapi import Request
from pydantic import SecretStr

from support.bash import find_bash
from supportops.config import Settings
from supportops.demo.client_ip import hash_ip, hashed_client_ip

REPO_ROOT = Path(__file__).resolve().parents[3]
DEPLOY = REPO_ROOT / "deploy"
RUNBOOK = REPO_ROOT / "docs" / "runbook-azure-vm.md"
REHEARSAL_SHA = "12acc36e7fbd5b4cba91d98cc074ff46927b2f00"  # spec R31


def read(rel: str) -> str:
    return (REPO_ROOT / rel).read_text(encoding="utf-8")


def runbook() -> str:
    return RUNBOOK.read_text(encoding="utf-8")


def runbook_section(heading: str) -> str:
    """One `### ` section of the runbook, up to the next heading of level 2 or 3."""
    text = runbook()
    start = text.index(f"### {heading}\n") + len(f"### {heading}\n")
    end = re.search(r"^#{2,3} ", text[start:], flags=re.MULTILINE)
    return text[start : start + end.start()] if end else text[start:]


# ---------- Dockerfile: the SPA stage (AC1, R1, R8; AC9 for HEALTHCHECK) ----------


def dockerfile_stages() -> list[tuple[str, str]]:
    """(stage name or "" for the unnamed one, stage text) in file order, comments removed."""
    lines = [line for line in read("Dockerfile").splitlines() if not line.lstrip().startswith("#")]
    text = "\n".join(lines).replace("\\\n", " ")
    parts = re.split(r"^(?=FROM\s)", text, flags=re.MULTILINE)
    stages = []
    for part in parts:
        header = re.match(r"FROM\s+\S+(?:\s+AS\s+(\S+))?", part)
        if header:
            stages.append((header.group(1) or "", part))
    return stages


def stage(name: str) -> str:
    found = [text for stage_name, text in dockerfile_stages() if stage_name == name]
    assert len(found) == 1, f"expected one stage named {name!r}"
    return found[0]


def runtime_stage() -> str:
    return dockerfile_stages()[-1][1]


# AC1 (R1): the lockfile is installed with `npm ci` before the build runs.
def test_spa_stage_installs_from_the_lockfile_then_builds() -> None:
    spa = stage("spa")

    lockfile = re.search(r"^COPY\s+.*frontend/package-lock\.json", spa, flags=re.MULTILINE)
    npm_ci = re.search(r"^RUN\s+npm ci\b", spa, flags=re.MULTILINE)
    build = re.search(r"^RUN\s+npm run build\b", spa, flags=re.MULTILINE)

    assert lockfile and npm_ci and build, "spa stage needs the lockfile, npm ci and the build"
    assert lockfile.start() < npm_ci.start() < build.start(), "order: lockfile, npm ci, build"


# AC1 (R1): only the build output crosses into the runtime, at a path outside /app.
def test_runtime_copies_only_the_spa_build_output_outside_app() -> None:
    copies = re.findall(r"^COPY\s+--from=spa\s+(\S+)\s+(\S+)", runtime_stage(), flags=re.MULTILINE)

    assert len(copies) == 1, f"the runtime must copy exactly one path from spa: {copies}"
    source, destination = copies[0]
    assert source.rstrip("/").endswith("/dist"), f"only dist/ may leave the spa stage: {source}"
    assert not (destination == "/app" or destination.startswith("/app/")), (
        f"{destination} is under /app, which breaks the 'no frontend/ in /app' image check"
    )


# AC1, AC8 (R8): the image sets the SPA setting to the path it copied the build to.
def test_image_points_spa_dir_at_the_copied_build() -> None:
    runtime = runtime_stage()
    destination = re.search(r"^COPY\s+--from=spa\s+\S+\s+(\S+)", runtime, flags=re.MULTILINE)
    spa_dir = re.search(r"\bSPA_DIR=(\S+)", runtime)

    assert destination and spa_dir, "runtime stage must copy the SPA and set SPA_DIR"
    assert spa_dir.group(1).rstrip("/") == destination.group(1).rstrip("/")


# AC1 (R1): no Node runtime, no npm and no frontend sources outside the spa stage.
def test_python_stages_never_see_node_or_sources() -> None:
    for name, text in dockerfile_stages():
        if name == "spa":
            continue
        assert not re.search(r"^COPY\s+(?!--from=)\S*frontend", text, flags=re.MULTILINE), name
        for run in re.findall(r"^RUN\s+(.*)$", text, flags=re.MULTILINE):
            assert not re.search(r"\b(npm|nodejs|node)\b", run), f"{name or 'runtime'}: {run}"
        assert not re.match(r"FROM\s+node", text), name


# AC9 (R9): no HEALTHCHECK, so nothing keeps Neon's prod branch awake.
def test_image_defines_no_healthcheck() -> None:
    for name, text in dockerfile_stages():
        assert not re.search(r"^HEALTHCHECK\b", text, flags=re.MULTILINE), name


# ---------- Vite base and its build check (AC3, R3) ----------


# AC3 (R3)
def test_vite_base_is_app() -> None:
    config = read("frontend/vite.config.ts")

    assert re.search(r"""^\s*base:\s*['"]/app/['"]""", config, flags=re.MULTILINE)


GOOD_INDEX = (
    "<!doctype html><html><head>"
    '<link rel="icon" type="image/svg+xml" href="/app/favicon.svg" />'
    '<script type="module" crossorigin src="/app/assets/index-abc123.js"></script>'
    '<link rel="stylesheet" crossorigin href="/app/assets/index-def456.css">'
    '</head><body><div id="root"></div></body></html>'
)


@pytest.fixture
def bash() -> str:
    path = find_bash()
    if path is None:
        pytest.skip("bash not available")
    return path


def check_spa_base(bash: str, dist: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed argv: bash + a repo script
        [bash, "scripts/check_spa_base.sh", dist.as_posix()],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def write_index(tmp_path: Path, html: str) -> Path:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_bytes(html.encode("utf-8"))
    return dist


# AC3 (R3)
def test_check_spa_base_accepts_an_index_under_app(bash: str, tmp_path: Path) -> None:
    result = check_spa_base(bash, write_index(tmp_path, GOOD_INDEX))

    assert result.returncode == 0, result.stderr


# AC3 (R3): a single URL outside /app/ fails the check.
@pytest.mark.parametrize(
    ("good", "bad"),
    [
        ('src="/app/assets/index-abc123.js"', 'src="/assets/index-abc123.js"'),
        ('src="/app/assets/index-abc123.js"', 'src="assets/index-abc123.js"'),
        ('src="/app/assets/index-abc123.js"', 'src="https://cdn.example.test/index.js"'),
        ('href="/app/favicon.svg"', 'href="/favicon.svg"'),
        ('href="/app/assets/index-def456.css"', 'href="/application/index.css"'),
    ],
)
def test_check_spa_base_rejects_a_url_outside_app(
    bash: str, tmp_path: Path, good: str, bad: str
) -> None:
    assert good in GOOD_INDEX
    result = check_spa_base(bash, write_index(tmp_path, GOOD_INDEX.replace(good, bad)))

    assert result.returncode != 0, f"{bad} was accepted"


# AC3 (R3): no build output is a failure, not a silent pass.
def test_check_spa_base_fails_without_an_index(bash: str, tmp_path: Path) -> None:
    empty = tmp_path / "dist"
    empty.mkdir()

    assert check_spa_base(bash, empty).returncode != 0


# ---------- Compose and Caddy (AC9, AC11, AC12; R9, R10, R11) ----------


def caddyfile_directives() -> str:
    """The Caddyfile with comments removed."""
    lines = (DEPLOY / "Caddyfile").read_text(encoding="utf-8").splitlines()
    return "\n".join(re.sub(r"#.*$", "", line) for line in lines)


# AC9 (R9): the Caddy image is a pinned version, never a moving tag.
def test_caddy_image_is_pinned_to_an_exact_version() -> None:
    compose = (DEPLOY / "compose.yaml").read_text(encoding="utf-8")
    images = re.findall(r"^\s*image:\s*(\S*caddy\S*)\s*$", compose, flags=re.MULTILINE)

    assert len(images) == 1, images
    assert re.fullmatch(r"caddy:\d+\.\d+\.\d+(-[a-z0-9.]+)?", images[0]), images[0]


# R10: the site domain comes from the environment, never written in the repo.
def test_caddyfile_reads_the_domain_from_the_environment() -> None:
    text = caddyfile_directives()
    site_blocks = re.findall(r"^(\S+)\s*\{\s*$", text, flags=re.MULTILINE)

    assert site_blocks == ["{$SITE_DOMAIN}"], site_blocks
    assert not re.search(r"\b[a-z0-9-]+\.(me|com|net|org|io|dev|app)\b", text, flags=re.I)
    assert re.search(r"^\s*reverse_proxy\s+app:10000\s*$", text, flags=re.MULTILINE)


# AC11 (R10): nothing that would hold back the SSE stream.
@pytest.mark.parametrize(
    "directive",
    ["encode", "gzip", "flush_interval", "request_buffers", "response_buffers", "buffer"],
)
def test_caddyfile_adds_no_buffering_or_compression(directive: str) -> None:
    assert not re.search(rf"(?<![\w$]){directive}\b", caddyfile_directives())


# AC12 (R11): Caddy writes X-Forwarded-For from the connection.
def test_caddyfile_trusts_no_proxy_and_never_rewrites_forwarded_for() -> None:
    text = caddyfile_directives()

    assert "trusted_proxies" not in text
    assert not re.search(r"header_up\s+\S*X-Forwarded-For", text, flags=re.IGNORECASE)


CADDY_SOCKET = "172.18.0.3"  # Caddy's address on the Compose network
REAL_CLIENT = "198.51.100.7"


def request_with_forwarded_for(value: str) -> Request:
    return Request(
        {
            "type": "http",
            "headers": [(b"x-forwarded-for", value.encode("latin-1"))],
            "client": (CADDY_SOCKET, 443),
        }
    )


# AC12 (R11): with TRUSTED_PROXY_COUNT=1, every forged value still hashes to the one real IP,
# whether Caddy replaced the header or appended the connection's address to it.
def test_forged_forwarded_for_values_count_as_one_ip() -> None:
    settings = Settings.model_construct(
        ip_hash_secret=SecretStr("test-secret-at-least-32-bytes-long!"), trusted_proxy_count=1
    )
    headers = [REAL_CLIENT] + [
        f"{forged}, {REAL_CLIENT}"
        for forged in ("203.0.113.1", "203.0.113.2", "10.0.0.1, 203.0.113.3", "not-an-ip")
    ]

    hashes = {hashed_client_ip(request_with_forwarded_for(h), settings) for h in headers}

    assert hashes == {hash_ip(REAL_CLIENT, "test-secret-at-least-32-bytes-long!")}


# ---------- Production env example (AC13, R13) ----------


def env_values(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            key, _, value = stripped.partition("=")
            values[key] = value
    return values


# AC13 (R13): the non-secret production values from the spec's table.
@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("APP_ENV", "'production'"),
        ("TRUSTED_PROXY_COUNT", "'1'"),
        ("WORKER_POLL_SECONDS", "'600'"),
        ("SPIKE_ENABLED", "'false'"),
        ("CORS_ORIGINS", "'[]'"),
        ("ONNX_THREADS", "'2'"),
    ],
)
def test_app_env_example_sets_the_r13_non_secret_values(key: str, value: str) -> None:
    assert env_values(DEPLOY / "app.env.example").get(key) == value


# ---------- Render removal (AC15, R22) ----------


# R22: comments that named Render as the deploy target are updated.
@pytest.mark.parametrize(
    "rel",
    ["backend/src/supportops/config.py", "backend/src/supportops/api/health.py", ".env.example"],
)
def test_render_is_not_named_in_config_or_health_comments(rel: str) -> None:
    assert not re.search(r"\bRender\b", read(rel)), f"{rel} still names Render"


# R22: 2g is the VM's real container limit now, not a stand-in.
@pytest.mark.parametrize("rel", [".github/workflows/ci.yml", "README.md"])
def test_2g_gate_is_not_called_a_stand_in(rel: str) -> None:
    assert not re.search(r"stand-?in", read(rel), flags=re.IGNORECASE), rel


# ---------- Runbook: building the VM (AC13, AC17, AC22, R12, R23) ----------


# AC22 (R23)
def test_runbook_installs_docker_from_dockers_apt_repository() -> None:
    text = runbook()

    assert "https://download.docker.com/linux/ubuntu" in text
    assert "docker-compose-plugin" in text


# R23
def test_runbook_says_the_docker_group_is_root_equivalent() -> None:
    assert re.search(r"docker`? group is root-equivalent", runbook(), flags=re.IGNORECASE)


# AC22 (R23): 2 GB, persistent across reboots, host only.
def test_runbook_makes_a_persistent_2g_host_swap_file() -> None:
    text = runbook()

    created = re.search(r"fallocate -l 2G (\S+)", text)
    assert created, "no 2G swap file is created"
    swapfile = created.group(1)
    assert re.search(rf"{re.escape(swapfile)} none swap sw 0 0.*/etc/fstab", text)
    assert "swapon --show" in text


# AC22 (R23)
def test_runbook_checks_unattended_upgrades_and_reboot_required() -> None:
    text = runbook()

    assert "systemctl is-enabled unattended-upgrades" in text
    assert "/var/run/reboot-required" in text
    assert re.search(r"sudo reboot", text)


# AC22 (R23)
def test_runbook_turns_off_password_ssh_login() -> None:
    text = runbook()

    assert "PasswordAuthentication no" in text
    assert "sshd -T | grep -i passwordauthentication" in text


# R12, R23
def test_runbook_limits_the_security_group_to_22_80_443() -> None:
    text = runbook()

    assert re.search(r"network security group", text, flags=re.IGNORECASE)
    assert re.search(r"22, 80,? and 443 only", text), "inbound 22, 80 and 443 only"


# R12
def test_runbook_says_docker_bypasses_ufw() -> None:
    assert re.search(r"Docker bypasses `?ufw`?", runbook())


# R23
def test_runbook_makes_the_ip_static_with_an_a_record() -> None:
    text = runbook()

    assert "--allocation-method Static" in text
    assert re.search(r"`A` record|\bA record\b", text)


# AC17 (R17): restrict plus a forced command that runs only deploy.sh.
def test_runbook_installs_the_deploy_key_restricted_to_deploy_sh() -> None:
    text = runbook()

    assert re.search(r"restrict,command=\"[^\"]*/opt/supportops/deploy\.sh\"", text)
    assert "authorized_keys" in text


# R16, R23: the pinned line is checked against the VM's own fingerprint.
def test_runbook_pins_the_host_key_by_fingerprint() -> None:
    section = runbook_section("8. Pinning the host key")

    assert "ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub" in section
    assert "StrictHostKeyChecking=yes" in section


# R23 (Q1): the VM pulls with no registry credential.
def test_runbook_makes_the_ghcr_package_public() -> None:
    text = runbook()

    assert re.search(r"GHCR package public", text, flags=re.IGNORECASE)
    assert "docker login" not in text


# AC13 (R13): the secrets file is 600, owned by the deploy user, every value single-quoted.
def test_runbook_secrets_file_is_600_and_single_quoted() -> None:
    text = runbook()

    assert "-m 600 ~/app.env.example /etc/supportops/app.env" in text
    assert "stat -c '%a %U' /etc/supportops/app.env" in text
    assert re.search(r"single-quoted", text, flags=re.IGNORECASE)
    assert "--env-file" not in text, "the secrets file must never reach Compose interpolation"


# R23 (Constraints: bash only)
def test_runbook_commands_are_bash_never_powershell() -> None:
    text = runbook()
    languages = set(re.findall(r"^\s*```(\S+)", text, flags=re.MULTILINE))

    assert "bash" in languages
    assert languages <= {"bash", "sql", "text"}, languages
    assert not re.search(r"\$env:|Get-ChildItem|Set-Content|\bpwsh\b", text)


# ---------- Runbook: rehearsal, database and VM checks (AC10, AC12, AC23, AC28, AC30) ----------


# AC30 (R31): the rehearsal deploys main's M3 image by hand through deploy.sh.
def test_runbook_rehearsal_deploys_the_m3_image_through_deploy_sh() -> None:
    assert f"/opt/supportops/deploy.sh {REHEARSAL_SHA}" in runbook()


# AC23 (R24 steps 3 and 4)
def test_runbook_database_checks_include_orders_and_indexed_documents() -> None:
    section = runbook_section("Production database setup")

    assert '"db":"ok"' in section
    assert "Try as customer" in section
    assert "indexed" in section


# AC10 (R9, R12)
def test_runbook_manual_checks_cover_memory_and_listeners() -> None:
    section = runbook_section("Manual checks")

    assert "{{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}" in section
    assert "2147483648 2147483648" in section
    assert "ss -tlnp" in section


# AC12 (R11)
def test_runbook_manual_checks_cover_the_forged_forwarded_for_logins() -> None:
    section = runbook_section("Manual checks")

    assert re.search(r"-H \"X-Forwarded-For: [^\"]*\$i\"", section), "a different value per login"
    assert "/demo/customer" in section
    assert "429" in section


# AC28 (R30): the commands that produce the measurements table.
def test_runbook_measurements_read_peak_memory_and_oom_flag() -> None:
    section = runbook_section("Measurements (R30)")

    assert "memory.peak" in section and "memory.current" in section
    assert "free -m" in section
    assert "{{.State.OOMKilled}}" in section and "{{.RestartCount}}" in section
