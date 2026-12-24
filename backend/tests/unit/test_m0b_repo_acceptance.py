"""Acceptance tests for spec 01 (M0b): committed docs, image, CI and deploy config.

Plain-text checks only (no YAML or Docker library), so they run on any machine without Docker
or network. Parts of AC16-AC19 and AC24 that need the live Render service are filled after
merge (tasks T25); those tests skip while ADR-0023 still marks them pending.

AC1:  test_adr0023_states_render_limit_with_source_and_date,
      test_adr0023_states_threshold_in_mib, test_adr0023_does_not_cite_free_docs_for_ram_cpu
AC12: test_dockerfile_uses_python313_base, test_dockerfile_runs_as_non_root,
      test_dockerfile_starts_single_uvicorn_on_port, test_dockerfile_has_no_entrypoint,
      test_ci_image_job_checks_platform_uid_and_files
AC13: test_dockerignore_keeps_path_out_of_build_context,
      test_dockerignore_keeps_build_inputs_in_context,
      test_repo_contains_no_real_secret, test_env_file_is_not_tracked
AC14: test_ci_runs_on_pull_request_and_main_push, test_ci_builds_amd64_with_layer_cache,
      test_ci_gating_smoke_is_2g_reranker_on, test_ci_512m_smokes_are_report_only,
      test_ci_writes_image_size_to_summary, test_smoke_script_disables_swap_and_checks_oom
AC4/R5: test_dockerfile_bakes_models_and_runs_offline
R13:  test_dockerfile_installs_locked_deps_without_dev_groups
R18/R20: test_ci_deploy_runs_after_ci_on_main_with_secret_hook,
         test_ci_registry_permission_is_scoped_to_jobs, test_ci_never_prints_secrets
AC19: test_adr0023_has_ci_measurement_rows, test_adr0023_decision_quotes_trigger_and_outcome,
      test_adr0023_records_date_sha_and_uncompressed_size,
      test_adr0023_render_measurements_recorded
AC20: test_readme_deploy_section_lists_scripts, test_resume_map_m0b_rows_have_no_placeholders
R24:  test_readme_deploy_section_describes_2g_gate_and_report_only_smokes
AC21: test_adr0023_records_health_timeouts
AC22: test_adr0022_describes_amd64_build_not_multi_arch
AC23: test_render_yaml_declares_service_settings, test_render_yaml_contains_no_dsn
AC24: test_adr0023_notes_app_init_is_part_of_cold_start,
      test_adr0023_render_app_init_seconds_recorded
"""

import fnmatch
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
ADR_0023 = REPO_ROOT / "docs" / "adr" / "0023-deployment-render-oracle.md"
DATE = re.compile(r"\b20\d\d-\d\d-\d\d\b")


def read(relative: str) -> str:
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


def adr0023() -> str:
    return ADR_0023.read_text(encoding="utf-8")


def heading_level(line: str) -> int:
    """Markdown heading level of a line (0 if it isn't a heading)."""
    stripped = line.lstrip("#")
    level = len(line) - len(stripped)
    return level if level and stripped.startswith(" ") else 0


def section(text: str, heading: str) -> str:
    """The text under a Markdown heading, up to the next heading of the same or higher level.

    Lines inside fenced code blocks (bash comments start with `#`) are never headings.
    """
    start: int | None = None
    level = 0
    in_fence = False
    collected: list[str] = []
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        line_level = 0 if in_fence else heading_level(line)
        if start is None:
            if line_level and line.lstrip("#").strip() == heading:
                start, level = 1, line_level
            continue
        if line_level and line_level <= level:
            break
        collected.append(line)
    if start is None:
        raise AssertionError(f"heading {heading!r} not found")
    return "\n".join(collected)


def measurements() -> str:
    return section(adr0023(), "Measurements (M0b)")


def table_rows(text: str) -> list[str]:
    return [line.replace("*", "").lower() for line in text.splitlines() if line.startswith("|")]


# ---------- ADR-0023: limits (AC1) ----------


# AC1
def test_adr0023_states_render_limit_with_source_and_date() -> None:
    lines = [line for line in adr0023().splitlines() if "512" in line]

    assert any(
        ("render.com/pricing" in line or "Render dashboard" in line) and DATE.search(line)
        for line in lines
    ), "no line pairs the 512 limit with its source and a check date"


# AC1
def test_adr0023_states_threshold_in_mib() -> None:
    # ~90% of 512 MiB, computed from the confirmed limit (R1, design Q4).
    assert re.search(r"460\.8\s*MiB", adr0023())


# AC1
def test_adr0023_does_not_cite_free_docs_for_ram_cpu() -> None:
    for line in adr0023().splitlines():
        if "render.com/docs/free" in line:
            assert "512" not in line, line
            assert "0.1 CPU" not in line, line


# ---------- Image (AC4, AC12, AC13, R13, R14) ----------


def dockerfile() -> str:
    return read("Dockerfile")


# AC12 (R13)
def test_dockerfile_uses_python313_base() -> None:
    # (image, stage name or "" for the unnamed runtime stage)
    stages = re.findall(r"^FROM\s+(\S+)(?:\s+AS\s+(\S+))?", dockerfile(), flags=re.MULTILINE)
    by_name = dict((name, image) for image, name in stages)

    # The Python stages run the app, so they follow ADR-0001. The spa stage only builds the
    # frontend, and nothing from it but dist/ reaches the runtime (spec 05, R1).
    assert set(by_name) == {"spa", "builder", ""}, stages
    assert by_name["builder"].startswith("python:3.13"), stages
    assert by_name[""].startswith("python:3.13"), stages
    assert by_name["spa"].startswith("node:22-"), stages


# R13
def test_dockerfile_installs_locked_deps_without_dev_groups() -> None:
    syncs = [
        line
        for line in dockerfile().splitlines()
        if "uv sync" in line and not line.lstrip().startswith("#")
    ]

    assert syncs, "dependencies must come from uv.lock via uv sync"
    for line in syncs:
        assert "--locked" in line, line
        assert "--no-default-groups" in line or "--no-dev" in line, line
        assert "--all-groups" not in line and "eval" not in line, line


# AC4 (R5: models baked at build time, never fetched by a running container)
def test_dockerfile_bakes_models_and_runs_offline() -> None:
    text = dockerfile()

    assert re.search(r"^RUN .*scripts/download_models\.sh", text, flags=re.MULTILINE)
    assert re.search(r"HF_HUB_OFFLINE=1", text)
    assert "MODELS_DIR=" in text


# AC12 (R13)
def test_dockerfile_runs_as_non_root() -> None:
    users = re.findall(r"^USER\s+(\S+)", dockerfile(), flags=re.MULTILINE)

    assert users, "the image must switch to a non-root user"
    assert users[-1] not in ("root", "0"), users[-1]


# AC12 (R13: one uvicorn process, no reload, bound to 0.0.0.0:$PORT, default 10000)
def test_dockerfile_starts_single_uvicorn_on_port() -> None:
    text = dockerfile()
    cmd = re.findall(r"^CMD\s+(.+)$", text, flags=re.MULTILINE)

    assert len(cmd) == 1
    assert "uvicorn" in cmd[0]
    assert "0.0.0.0" in cmd[0]  # noqa: S104 - asserting the container binds all interfaces
    assert "$PORT" in cmd[0]
    assert "--reload" not in cmd[0]
    assert "--workers 1" in cmd[0]
    assert re.search(r"\bPORT=10000\b", text)


# AC12 (`docker run --rm <image> id -u` must run `id`, so no ENTRYPOINT wrapper)
def test_dockerfile_has_no_entrypoint() -> None:
    assert not re.search(r"^ENTRYPOINT", dockerfile(), flags=re.MULTILINE)


def dockerignore_patterns() -> list[str]:
    return [
        line.strip()
        for line in read(".dockerignore").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def is_ignored(path: str, patterns: list[str]) -> bool:
    """Docker semantics, simplified: the last matching pattern wins; `!` re-includes.

    A pattern matching a parent directory matches everything below it.
    """
    parts = path.split("/")
    prefixes = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
    ignored = False
    for raw in patterns:
        negate = raw.startswith("!")
        pattern = (raw[1:] if negate else raw).strip("/")
        if any(fnmatch.fnmatchcase(prefix, pattern) for prefix in prefixes):
            ignored = not negate
    return ignored


# AC13 (R14)
@pytest.mark.parametrize(
    "path",
    [
        ".env",
        ".env.local",
        ".env.production",
        "venv/Lib/site-packages/x.py",
        "venv/bin/python",
        ".venv/bin/python",
        ".models/models--BAAI--bge-small-en-v1.5/model.onnx",
        "node_modules/pkg/index.js",
        "frontend/node_modules/pkg/index.js",
        "frontend/dist/index.html",
        "frontend/.env.local",
        "docs/learning/PROFILE.md",
        ".pytest_cache/v/cache/nodeids",
        ".mypy_cache/3.13/x.json",
        ".ruff_cache/0.1/x",
        "backend/src/supportops/__pycache__/main.cpython-313.pyc",
    ],
)
def test_dockerignore_keeps_path_out_of_build_context(path: str) -> None:
    assert is_ignored(path, dockerignore_patterns()), f"{path} would enter the build context"


# AC13 (the allowlist must still let the build inputs in)
@pytest.mark.parametrize(
    "path",
    [
        "pyproject.toml",
        "uv.lock",
        "scripts/download_models.sh",
        "backend/src/supportops/main.py",
        "backend/src/supportops/spike/steps.py",
        "frontend/src/main.tsx",
        "frontend/package-lock.json",
    ],
)
def test_dockerignore_keeps_build_inputs_in_context(path: str) -> None:
    assert not is_ignored(path, dockerignore_patterns()), f"{path} is missing from the context"


def tracked_files() -> list[str]:
    git = shutil.which("git")
    if git is None:
        pytest.skip("git not available")
    result = subprocess.run(  # noqa: S603 - fixed argv
        [git, "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, check=True
    )
    return [p for p in result.stdout.decode("utf-8").split("\0") if p]


# Patterns of real credentials (placeholders like ep-xxxx or USER:PASSWORD don't match).
SECRET_PATTERNS = {
    "neon endpoint host": re.compile(r"ep-[a-z]+-[a-z]+-[a-z0-9]{6,}(?:-pooler)?\.[a-z0-9.-]*neon"),
    "neon password": re.compile(r"npg_[A-Za-z0-9]{10,}"),
    "render deploy hook": re.compile(r"api\.render\.com/deploy/srv-[a-z0-9]{6,}\?key=[\w-]{6,}"),
    "github token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
}


# AC13 (R20: no deploy hook URL, Neon URL or registry token in the repo)
def test_repo_contains_no_real_secret() -> None:
    this_file = Path(__file__).resolve()
    hits: list[str] = []
    for rel in tracked_files():
        path = REPO_ROOT / rel
        if path.resolve() == this_file or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue  # binary file
        for label, pattern in SECRET_PATTERNS.items():
            hits.extend(f"{rel}: {label}" for _ in pattern.finditer(text))

    assert hits == [], f"possible secrets committed: {hits}"


# AC13 (R20)
def test_env_file_is_not_tracked() -> None:
    tracked = tracked_files()

    env_files = [p for p in tracked if Path(p).name.startswith(".env") and p != ".env.example"]
    assert env_files == [], env_files


# ---------- CI (AC12, AC14, R15, R16, R18, R20) ----------


def ci() -> str:
    return read(".github/workflows/ci.yml")


def job(name: str) -> str:
    """The text of one job in ci.yml (from `  <name>:` to the next two-space-indented key)."""
    match = re.search(rf"^  {name}:\n(.*?)(?=^  \S|\Z)", ci(), flags=re.MULTILINE | re.DOTALL)
    assert match, f"job {name!r} not found in ci.yml"
    return match.group(1)


# AC14 (R15: every pull request and every push to main)
def test_ci_runs_on_pull_request_and_main_push() -> None:
    on_block = re.search(r"^on:\n(.*?)(?=^\S)", ci(), flags=re.MULTILINE | re.DOTALL)

    assert on_block
    assert "pull_request" in on_block.group(1)
    assert re.search(r"push:\s*\n\s*branches:\s*\[\s*main\s*\]", on_block.group(1))


# AC14 (R15.1)
def test_ci_builds_amd64_with_layer_cache() -> None:
    image = job("image")

    assert "docker/build-push-action" in image
    assert re.search(r"platforms:\s*linux/amd64\s*$", image, flags=re.MULTILINE)
    assert "cache-from:" in image and "cache-to:" in image


# AC12
def test_ci_image_job_checks_platform_uid_and_files() -> None:
    image = job("image")

    assert "{{.Os}}/{{.Architecture}}" in image and "linux/amd64" in image
    assert re.search(r"docker run --rm \S+ id -u", image)
    for path in (".env", "venv", "frontend"):
        assert path in image, f"image job does not check {path} is absent"


def smoke_lines() -> list[str]:
    return [line.strip() for line in job("image").splitlines() if "smoke_container.sh" in line]


# AC14 (R15.2, R16: the gate)
def test_ci_gating_smoke_is_2g_reranker_on() -> None:
    gates = [line for line in smoke_lines() if "MEMORY_LIMIT=2g" in line]

    assert len(gates) == 1, smoke_lines()
    gate = gates[0]
    assert gate.endswith(" true"), gate
    assert "REPORT_ONLY=1" not in gate, "the 2g run must gate the job"
    assert "ONNX_THREADS=1" in gate


# AC14 (R15.6, R16: Render-limit runs are report-only, reranker on and off)
def test_ci_512m_smokes_are_report_only() -> None:
    runs = [line for line in smoke_lines() if "MEMORY_LIMIT=512m" in line]

    assert sorted(line.split()[-1] for line in runs) == ["false", "true"], runs
    for line in runs:
        assert "REPORT_ONLY=1" in line, line
        assert "ONNX_THREADS=1" in line, line


# AC14 (R15.7)
def test_ci_writes_image_size_to_summary() -> None:
    image = job("image")

    assert "{{.Size}}" in image
    assert "GITHUB_STEP_SUMMARY" in image


# SR1 (a host that forgets APP_ENV gets production settings; the smoke run opts in to development)
def test_image_defaults_to_production_and_smoke_opts_out() -> None:
    assert re.search(r"^\s+APP_ENV=production\b", dockerfile(), flags=re.MULTILINE)
    assert "-e APP_ENV=development" in read("scripts/smoke_container.sh")


# AC14 (R15.2, R15.5: HF offline, no swap hiding an OOM, OOM state checked)
def test_smoke_script_disables_swap_and_checks_oom() -> None:
    script = read("scripts/smoke_container.sh")

    assert "--memory-swap" in script
    assert "HF_HUB_OFFLINE=1" in script
    assert "SPIKE_ENABLED=true" in script
    assert "{{.State.OOMKilled}}" in script


# R18, R20
def test_ci_deploy_runs_after_ci_on_main_with_secret_hook() -> None:
    deploy = job("deploy")

    needs = re.search(r"needs:\s*\[([^\]]*)\]", deploy)
    assert needs
    assert {n.strip() for n in needs.group(1).split(",")} >= {"backend", "frontend", "image"}
    assert "github.event_name == 'push'" in deploy
    assert "refs/heads/main" in deploy
    assert "secrets.RENDER_DEPLOY_HOOK_URL" in deploy
    assert "imgURL" in deploy
    assert "${GITHUB_SHA}" in deploy
    # No hook configured (no Render service): warn and skip, don't fail the run on main.
    assert re.search(r"::warning::RENDER_DEPLOY_HOOK_URL not set[^\n]*\n\s*exit 0\b", deploy)


# Security: least privilege (only registry jobs get packages: write)
def test_ci_registry_permission_is_scoped_to_jobs() -> None:
    header = ci().split("\njobs:", 1)[0]

    assert re.search(r"^permissions:\s*\n\s+contents:\s*read", header, flags=re.MULTILINE)
    assert "packages: write" not in header
    assert "packages: write" not in job("backend")
    assert "packages: write" not in job("frontend")


# R20 (CI never echoes secrets)
def test_ci_never_prints_secrets() -> None:
    text = ci()

    assert "set -x" not in text
    assert not re.search(r"curl[^\n]*\s-v\b", text)
    assert not re.search(r"(echo|printf)[^\n]*\$\{?RENDER_DEPLOY_HOOK_URL", text)


# ---------- render.yaml (AC23, R19) ----------


def render_yaml() -> str:
    return read("render.yaml")


# AC23 (R19)
def test_render_yaml_declares_service_settings() -> None:
    text = render_yaml()

    assert re.search(r"^\s+plan:\s*free\s*$", text, flags=re.MULTILINE)
    assert re.search(r"^\s+healthCheckPath:\s*/health\s*$", text, flags=re.MULTILINE)
    assert re.search(r"key:\s*APP_ENV\s*\n\s+value:\s*production", text)
    for key in ("CORS_ORIGINS", "SPIKE_ENABLED", "RERANKER_ENABLED"):
        assert re.search(rf"- key:\s*{key}\b", text), f"{key} not declared"


# AC23 (R19, R20: the DSN never enters the repo)
def test_render_yaml_contains_no_dsn() -> None:
    text = render_yaml()

    assert not re.search(r"postgres(ql)?(\+\w+)?://", text), "a DSN is committed in render.yaml"
    assert "neon.tech" not in text


# ---------- ADR-0023 measurements and decision (AC19, AC21, AC24) ----------


# AC19
def test_adr0023_has_ci_measurement_rows() -> None:
    rows = table_rows(measurements())

    def has_row(*needles: str) -> bool:
        return any(all(n in row for n in needles) for row in rows)

    assert has_row("ci", "2g", "reranker on"), "missing CI 2g reranker-on row"
    assert has_row("ci", "512m", "reranker on"), "missing CI 512m reranker-on row"
    assert has_row("ci", "512m", "reranker off"), "missing CI 512m reranker-off row"
    assert has_row("ci", "512m", "reranker on", "yes"), "512m reranker-on row must show the OOM"
    assert has_row("render", "reranker on", "not run: oom-killed in ci"), (
        "the Render reranker-on row must say it was not run"
    )


# AC19 (R23: decision applies the trigger as worded)
def test_adr0023_decision_quotes_trigger_and_outcome() -> None:
    decision = [line for line in adr0023().splitlines() if "Oracle planned before M2" in line]

    assert decision, "no decision sentence with the outcome"
    assert any("460.8" in line and re.search(r"out-of-memory|OOM", line) for line in decision), (
        "the decision must quote the trigger (460.8 MiB peak RSS or an OOM kill)"
    )


# AC19 (date, SHA, uncompressed image size)
def test_adr0023_records_date_sha_and_uncompressed_size() -> None:
    text = measurements()

    assert DATE.search(text)
    assert re.search(r"`[0-9a-f]{7,40}`", text), "no commit SHA recorded"
    assert re.search(r"uncompressed[^\n]*?\d+(\.\d+)?\s*MiB", text, flags=re.IGNORECASE)


# AC19, AC16, AC18 (filled after merge, tasks T25)
def test_adr0023_render_measurements_recorded() -> None:
    text = measurements()
    render_off = [r for r in table_rows(text) if "render" in r and "reranker off" in r]
    assert render_off, "missing the Render reranker-off row"
    if "pending" in render_off[0] or "_pending (T25)_" in text:
        pytest.skip(
            "T25 pending: Render memory, cold-start and image-size rows are recorded in "
            "ADR-0023 after merge (docs/specs/01-m0b-memory-spike-render-deploy/tasks.md T25)"
        )

    assert re.search(r"\d+(\.\d+)?|oom-killed", render_off[0].split("|", 2)[2])
    assert re.search(r"median[^\n]*\d", text, flags=re.IGNORECASE), "no cold-start median"
    assert re.search(r"compressed[^\n]*?\d+(\.\d+)?\s*MiB", text, flags=re.IGNORECASE)


# AC21
def test_adr0023_records_health_timeouts() -> None:
    text = adr0023()

    assert re.search(r"\b3 s\b", text), "3 s connect timeout not recorded"
    assert re.search(r"\b4 s\b", text), "4 s overall timeout not recorded"


# AC24
def test_adr0023_notes_app_init_is_part_of_cold_start() -> None:
    lines = [line for line in measurements().splitlines() if "app_init_seconds" in line]

    assert any("every cold start" in line for line in lines), (
        "ADR-0023 must note app_init_seconds is paid on every cold start"
    )


# AC24 (Render value, filled after merge)
def test_adr0023_render_app_init_seconds_recorded() -> None:
    text = measurements()
    if "_pending (T25)_" in text:
        pytest.skip(
            "T25 pending: Render app_init_seconds is recorded in ADR-0023 after merge "
            "(docs/specs/01-m0b-memory-spike-render-deploy/tasks.md T25)"
        )

    assert re.search(r"Render[^\n]*app_init_seconds[^\n]*\d", text)


# ---------- ADR-0022, README, resume map (AC20, AC22) ----------


# AC22
def test_adr0022_describes_amd64_build_not_multi_arch() -> None:
    paths = list((REPO_ROOT / "docs" / "adr").glob("0022-*.md"))
    assert len(paths) == 1
    text = paths[0].read_text(encoding="utf-8")

    assert "multi-arch Docker build check" not in text
    assert "multi-arch" not in text
    assert "linux/amd64" in text
    assert "smoke" in text
    assert re.search(r"arm64[^\n]*Oracle", text)


# AC20
@pytest.mark.parametrize(
    "script", ["download_models.sh", "measure_rss.sh", "measure_cold_start.sh"]
)
def test_readme_deploy_section_lists_scripts(script: str) -> None:
    deploy = section(read("README.md"), "Deploy")

    assert f"scripts/{script}" in deploy


# R24 (the documented pipeline matches R15 as amended 2026-12-17: 2g gate, 512m report-only)
def test_readme_deploy_section_describes_2g_gate_and_report_only_smokes() -> None:
    deploy = section(read("README.md"), "Deploy")

    assert re.search(r"\b2g\b|2 GiB|2 GB", deploy), "README still omits the 2g gating smoke"
    assert re.search(r"report[- ]only", deploy, flags=re.IGNORECASE), (
        "README must say the 512 MiB smokes are report-only"
    )


# AC20
def test_resume_map_m0b_rows_have_no_placeholders() -> None:
    rows = [line for line in read("docs/04-resume-map.md").splitlines() if "M0b" in line]

    assert rows, "the resume map has no M0b rows"
    for row in rows:
        assert "…" not in row, row
        assert "..." not in row, row
