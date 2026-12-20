"""The leak counter must be able to fail: it reports a foreign row, and CI stops on one (AC31)."""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from support.leaks import LeakCounter

REPO_ROOT = Path(__file__).resolve().parents[3]


# AC31 (self-test)
def test_one_foreign_row_is_reported_as_one_leak() -> None:
    own, foreign, unseen = uuid4(), uuid4(), uuid4()
    counter = LeakCounter()

    assert counter.record("clean", [own], [foreign, unseen]) == 0
    assert counter.record("leaky", [own, foreign], [foreign, unseen]) == 1

    assert (counter.probes, counter.leaks) == (2, 1)
    assert counter.leaks_by_probe == {"leaky": 1}


def test_probe_without_foreign_ids_is_rejected() -> None:
    with pytest.raises(ValueError, match="no foreign IDs"):
        LeakCounter().record("pointless", [uuid4()], [])


def run_check(report: Path, summary: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed argv: this interpreter and a repo script
        [sys.executable, "scripts/check_leaks.py", str(report)],
        cwd=REPO_ROOT,
        env={**os.environ, "GITHUB_STEP_SUMMARY": str(summary)},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


# AC31
@pytest.mark.parametrize(
    ("report", "exit_code"),
    [
        ({"probes": 12, "leaks": 0, "leaks_by_probe": {}}, 0),
        ({"probes": 12, "leaks": 1, "leaks_by_probe": {"list_orders": 1}}, 1),
        ({"probes": 0, "leaks": 0, "leaks_by_probe": {}}, 1),
    ],
    ids=["clean", "one-leak", "no-probes"],
)
def test_check_leaks_exit_code_and_summary(
    tmp_path: Path, report: dict[str, Any], exit_code: int
) -> None:
    path, summary = tmp_path / "leaks.json", tmp_path / "summary.md"
    path.write_text(json.dumps(report), encoding="utf-8")

    result = run_check(path, summary)

    assert result.returncode == exit_code, result.stdout + result.stderr
    for text in (result.stdout, summary.read_text(encoding="utf-8")):
        assert f"{report['leaks']}" in text and f"{report['probes']}" in text
    for probe in report["leaks_by_probe"]:
        assert probe in result.stdout


# AC31
def test_check_leaks_fails_when_the_report_is_missing(tmp_path: Path) -> None:
    result = run_check(tmp_path / "missing.json", tmp_path / "summary.md")

    assert result.returncode == 1
    assert "missing.json" in result.stdout


# AC31 (round trip: what pytest writes is what the script reads)
def test_written_report_is_readable_by_check_leaks(tmp_path: Path) -> None:
    counter = LeakCounter()
    counter.record("probe", [], [uuid4()])
    counter.write(tmp_path / "leaks.json")

    assert run_check(tmp_path / "leaks.json", tmp_path / "summary.md").returncode == 0
