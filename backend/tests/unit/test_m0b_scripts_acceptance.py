"""Acceptance tests for spec 01 (M0b): the bash measurement and smoke scripts.

The scripts talk HTTP (curl) or Docker, so they run here against a local fake server or a stub
`docker` on PATH: no network, no Docker, no models. They need bash with curl and awk (Git Bash
on Windows, any Linux shell in CI) and are skipped when that is missing.

AC17: test_measure_rss_prints_one_well_formed_row,
      test_measure_rss_verdict_compares_peak_with_90_percent,
      test_measure_rss_null_memory_prints_na_and_verdict_na,
      test_measure_rss_header_flag_prints_table_header,
      test_measure_rss_memory_limit_override_changes_verdict,
      test_measure_rss_spike_disabled_exits_1
AC18: test_measure_cold_start_prints_seconds_and_utc,
      test_measure_cold_start_waits_until_health_is_ok
AC14 (R16): test_smoke_container_oom_kill_fails_gate_but_not_report_only
Spec 02 R42: test_smoke_container_requires_the_app_role_url,
             test_smoke_container_passes_only_the_app_role_url,
             test_ci_role_script_creates_two_unprivileged_roles,
             test_ci_jobs_create_roles_and_use_the_right_one
"""

import json
import os
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
HEALTH_OK = (200, '{"status":"ok","db":"ok"}')
# Columns from design.md: label | reranker | after_imports | after_models | steady | peak |
# cgroup_peak | steady_% | peak_% | verdict
COLUMNS = 10
PEAK, VERDICT, PEAK_PCT, STEADY_PCT = 5, 9, 8, 7

Response = tuple[int, str]


def find_bash() -> str | None:
    """Git Bash on Windows (never WSL's System32 bash, which can't see this process's files)."""
    found = shutil.which("bash")
    if found and "system32" not in found.lower() and "windowsapps" not in found.lower():
        return found
    if sys.platform == "win32":
        candidates = [Path(r"C:\Program Files\Git\bin\bash.exe")]
        git = shutil.which("git")
        if git:
            root = Path(git).resolve().parents[1]
            candidates[:0] = [root / "bin" / "bash.exe", root / "usr" / "bin" / "bash.exe"]
        for candidate in candidates:
            if candidate.exists():
                return str(candidate)
    return None


@pytest.fixture(scope="module")
def bash() -> str:
    path = find_bash()
    if path is None:
        pytest.skip("bash not available")
    probe = subprocess.run(  # noqa: S603 - fixed argv
        [path, "-c", "command -v curl && command -v awk"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if probe.returncode != 0:
        pytest.skip("bash without curl/awk")
    return path


def run_script(
    bash: str, script: str, *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    full_env = {**os.environ, **(env or {})}
    return subprocess.run(  # noqa: S603 - fixed argv: bash + a repo script
        [bash, f"scripts/{script}", *args],
        cwd=REPO_ROOT,
        env=full_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


@pytest.fixture
def fake_server() -> Iterator[Callable[[dict[str, list[Response]]], str]]:
    """Start a local HTTP server; each path answers its responses in order (the last repeats)."""
    servers: list[ThreadingHTTPServer] = []

    def start(routes: dict[str, list[Response]]) -> str:
        queues = {path: list(responses) for path, responses in routes.items()}
        lock = threading.Lock()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                with lock:
                    queue = queues.get(self.path, [(404, '{"detail":"Not Found"}')])
                    status, body = queue.pop(0) if len(queue) > 1 else queue[0]
                payload = body.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args: Any) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_address[1]}"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def spike_body(**overrides: Any) -> str:
    """A /spike report shaped as design.md specifies, serialised compactly like FastAPI does."""
    step = {"status": "ok", "duration_ms": 1.0, "error": None}
    report: dict[str, Any] = {
        "reranker_enabled": False,
        "onnx_threads": 1,
        "git_sha": "6909ee7",
        "app_init_seconds": 2.41,
        "settle_seconds": 2.0,
        "rss_after_imports_mib": 251.3,
        "rss_after_models_mib": 476.8,
        "rss_steady_mib": 400.0,
        "rss_peak_mib": 410.0,
        "cgroup_current_mib": 380.0,
        "cgroup_peak_mib": 420.1,
        "cgroup_limit_mib": 512.0,
        "init": {k: step for k in ("imports", "graph", "presidio", "embedder", "llm_clients")}
        | {"reranker": {"status": "skipped", "duration_ms": None, "error": None}},
        "steps": {k: step for k in ("embed", "presidio_analyze", "db")}
        | {"rerank": {"status": "skipped", "duration_ms": None, "error": None}},
    }
    report.update(overrides)
    return json.dumps(report, separators=(",", ":"))


def cells(row: str) -> list[str]:
    assert row.startswith("|") and row.endswith("|"), f"not a Markdown row: {row!r}"
    return [c.strip() for c in row.strip("|").split("|")]


def output_lines(result: subprocess.CompletedProcess[str]) -> list[str]:
    return [line for line in result.stdout.splitlines() if line.strip()]


# AC17
def test_measure_rss_prints_one_well_formed_row(
    bash: str, fake_server: Callable[[dict[str, list[Response]]], str]
) -> None:
    body = spike_body(rss_peak_mib=493.1)
    base = fake_server({"/health": [HEALTH_OK], "/spike": [(200, body)]})

    result = run_script(bash, "measure_rss.sh", base, "render-test")

    assert result.returncode == 0, result.stderr
    lines = output_lines(result)
    assert len(lines) == 1, lines
    row = cells(lines[0])
    assert len(row) == COLUMNS, row
    assert row[0] == "render-test"
    assert row[1] == "false"
    assert row[2:5] == ["251.3", "476.8", "400.0"]
    assert row[PEAK] == "493.1"
    assert row[6] == "420.1"
    assert float(row[PEAK_PCT].rstrip("%")) == pytest.approx(493.1 * 100 / 512, abs=0.1)
    assert float(row[STEADY_PCT].rstrip("%")) == pytest.approx(400.0 * 100 / 512, abs=0.1)
    assert row[VERDICT] == "FAIL"


# AC17 (trigger: peak RSS above ~90% of 512 MiB = 460.8 MiB fails)
@pytest.mark.parametrize(
    ("peak", "verdict"),
    [(300.0, "PASS"), (460.8, "PASS"), (460.9, "FAIL"), (600.0, "FAIL")],
)
def test_measure_rss_verdict_compares_peak_with_90_percent(
    bash: str,
    fake_server: Callable[[dict[str, list[Response]]], str],
    peak: float,
    verdict: str,
) -> None:
    # Steady stays low, so only the peak can decide the verdict.
    body = spike_body(rss_steady_mib=100.0, rss_peak_mib=peak)
    base = fake_server({"/health": [HEALTH_OK], "/spike": [(200, body)]})

    result = run_script(bash, "measure_rss.sh", base)

    assert result.returncode == 0, "PASS and FAIL both exit 0"
    assert cells(output_lines(result)[-1])[VERDICT] == verdict


# AC17 (local Windows row: memory values null -> n/a, verdict N/A)
def test_measure_rss_null_memory_prints_na_and_verdict_na(
    bash: str, fake_server: Callable[[dict[str, list[Response]]], str]
) -> None:
    nulls = {
        name: None
        for name in (
            "rss_after_imports_mib",
            "rss_after_models_mib",
            "rss_steady_mib",
            "rss_peak_mib",
            "cgroup_current_mib",
            "cgroup_peak_mib",
            "cgroup_limit_mib",
        )
    }
    base = fake_server({"/health": [HEALTH_OK], "/spike": [(200, spike_body(**nulls))]})

    result = run_script(bash, "measure_rss.sh", base, "local")

    assert result.returncode == 0, result.stderr
    row = cells(output_lines(result)[-1])
    assert len(row) == COLUMNS
    assert row[2:9] == ["n/a"] * 7, row
    assert row[VERDICT] == "N/A"


# AC17
def test_measure_rss_header_flag_prints_table_header(
    bash: str, fake_server: Callable[[dict[str, list[Response]]], str]
) -> None:
    base = fake_server({"/health": [HEALTH_OK], "/spike": [(200, spike_body())]})

    result = run_script(bash, "measure_rss.sh", base, "local", "--header")

    assert result.returncode == 0, result.stderr
    lines = output_lines(result)
    assert len(lines) == 3, lines
    assert len(cells(lines[0])) == COLUMNS
    assert all(set(c) <= set("-: ") for c in cells(lines[1])), "second line is the separator"
    assert len(cells(lines[2])) == COLUMNS


# AC17 (the limit is configurable for other hosts)
def test_measure_rss_memory_limit_override_changes_verdict(
    bash: str, fake_server: Callable[[dict[str, list[Response]]], str]
) -> None:
    body = spike_body(rss_peak_mib=592.0)  # the CI 2g reranker-on peak
    base = fake_server({"/health": [HEALTH_OK], "/spike": [(200, body)]})

    result = run_script(bash, "measure_rss.sh", base, env={"MEMORY_LIMIT_MIB": "2048"})

    assert result.returncode == 0, result.stderr
    assert cells(output_lines(result)[-1])[VERDICT] == "PASS"


# AC17 (design: a 404 from /spike means the spike is off)
def test_measure_rss_spike_disabled_exits_1(
    bash: str, fake_server: Callable[[dict[str, list[Response]]], str]
) -> None:
    base = fake_server({"/health": [HEALTH_OK], "/spike": [(404, '{"detail":"Not Found"}')]})

    result = run_script(bash, "measure_rss.sh", base)

    assert result.returncode == 1
    assert "spike disabled" in result.stderr + result.stdout
    assert not any(line.startswith("|") for line in output_lines(result))


COLD_START_LINE = re.compile(
    r"^cold_start_seconds=(\d+(?:\.\d+)?) utc=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$"
)


# AC18
def test_measure_cold_start_prints_seconds_and_utc(
    bash: str, fake_server: Callable[[dict[str, list[Response]]], str]
) -> None:
    base = fake_server({"/health": [HEALTH_OK]})

    result = run_script(bash, "measure_cold_start.sh", base)

    assert result.returncode == 0, result.stderr
    match = COLD_START_LINE.match(output_lines(result)[-1])
    assert match, result.stdout
    assert float(match.group(1)) >= 0


# AC18 (R22: timed until the first /health 200 with "status":"ok"; Render answers 502 while waking)
def test_measure_cold_start_waits_until_health_is_ok(
    bash: str, fake_server: Callable[[dict[str, list[Response]]], str]
) -> None:
    base = fake_server({"/health": [(502, "waking up"), HEALTH_OK]})

    result = run_script(bash, "measure_cold_start.sh", base)

    assert result.returncode == 0, result.stderr
    match = COLD_START_LINE.match(output_lines(result)[-1])
    assert match, result.stdout
    assert float(match.group(1)) > 0, "a retry happened, so the cold start can't be zero"


STUB_DOCKER = """#!/usr/bin/env bash
# Stub docker: the container has already stopped; STUB_OOM says whether the kernel killed it.
case "$1" in
  run) echo stub-container-id ;;
  inspect)
    case "$3" in
      *Running*) echo false ;;
      *OOMKilled*) echo "$STUB_OOM" ;;
    esac ;;
  logs) echo "stub logs" ;;
  *) ;;
esac
"""


# AC14 (R16: an OOM kill fails the gating run; the 512 MiB runs only record it)
@pytest.mark.parametrize(
    ("report_only", "oom", "expect_success", "expect_in_summary"),
    [
        ("0", "true", False, None),
        ("0", "false", False, None),
        ("1", "true", True, "OOM-killed"),
        ("1", "false", True, "|"),
    ],
    ids=["gate-oom", "gate-crash", "report-only-oom", "report-only-crash"],
)
def test_smoke_container_oom_kill_fails_gate_but_not_report_only(
    bash: str,
    tmp_path: Path,
    report_only: str,
    oom: str,
    expect_success: bool,
    expect_in_summary: str | None,
) -> None:
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir()
    stub = stub_dir / "docker"
    stub.write_bytes(STUB_DOCKER.encode("utf-8"))  # LF endings
    stub.chmod(0o755)
    summary = tmp_path / "summary.md"
    summary.write_text("", encoding="utf-8")

    result = run_script(
        bash,
        "smoke_container.sh",
        "supportops:ci",
        "true",
        env={
            "PATH": f"{stub_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            "STUB_OOM": oom,
            "REPORT_ONLY": report_only,
            "MEMORY_LIMIT": "512m",
            "APP_DATABASE_URL": "postgresql+psycopg://postgres:postgres@localhost:5432/ci",
            "GITHUB_STEP_SUMMARY": summary.as_posix(),
        },
    )

    output = result.stdout + result.stderr
    assert f"OOMKilled={oom}" in output, output
    if expect_success:
        assert result.returncode == 0, f"report-only must not fail the job:\n{output}"
        assert expect_in_summary is not None
        assert expect_in_summary in summary.read_text(encoding="utf-8"), "no summary row"
    else:
        assert result.returncode != 0, f"the gating run must fail:\n{output}"


# ---------- Spec 02 (M1): database roles in CI (R42) ----------


# R42 (the API never gets the owner URL, so a run with only DATABASE_URL must stop)
def test_smoke_container_requires_the_app_role_url(bash: str) -> None:
    result = run_script(
        bash,
        "smoke_container.sh",
        "supportops:ci",
        "true",
        env={"APP_DATABASE_URL": "", "DATABASE_URL": "postgresql://owner@localhost/ci"},
    )

    assert result.returncode != 0
    assert "APP_DATABASE_URL must be set" in result.stderr


# R42
def test_smoke_container_passes_only_the_app_role_url() -> None:
    script = (REPO_ROOT / "scripts" / "smoke_container.sh").read_text(encoding="utf-8")

    assert re.search(r'-e APP_DATABASE_URL="\$APP_DATABASE_URL"', script)
    assert "-e DATABASE_URL" not in script


# R42 (a superuser or BYPASSRLS role would skip every policy)
def test_ci_role_script_creates_two_unprivileged_roles() -> None:
    sql = (REPO_ROOT / "scripts" / "ci_create_roles.sql").read_text(encoding="utf-8")
    statements = dict(re.findall(r"CREATE ROLE (\w+) ([^;]+);", sql))

    assert set(statements) == {"supportops_owner", "supportops_app"}
    for role, options in statements.items():
        for option in ("NOSUPERUSER", "NOBYPASSRLS", "NOCREATEDB", "NOCREATEROLE"):
            assert option in options.split(), f"{role} lacks {option}"


# Spec 03, R1: CI's owner role isn't a superuser, so the superuser creates pgvector first.
def test_ci_role_script_creates_the_vector_extension() -> None:
    sql = (REPO_ROOT / "scripts" / "ci_create_roles.sql").read_text(encoding="utf-8")

    assert "CREATE EXTENSION IF NOT EXISTS vector;" in sql


# R42
def test_ci_jobs_create_roles_and_use_the_right_one() -> None:
    workflow = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    users = dict(re.findall(r"^\s+(\w*DATABASE_URL): postgresql\+psycopg://(\w+):", workflow, re.M))

    assert users == {
        "TEST_DATABASE_URL": "supportops_owner",
        "TEST_APP_DATABASE_URL": "supportops_app",
        "TEST_SUPERUSER_DATABASE_URL": "postgres",
        "APP_DATABASE_URL": "supportops_app",
    }
    assert workflow.count("< scripts/ci_create_roles.sql") == 2, "backend and image jobs"
