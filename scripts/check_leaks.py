"""Fail CI if an isolation probe returned another tenant's or customer's row (spec 02, R43).

Usage:  python scripts/check_leaks.py <report.json>
Reads the totals pytest wrote (LEAK_REPORT), prints them and adds them to the job summary.
Exits 1 on any leak, on zero probes (the tests were skipped) or if the report is missing.
"""

import json
import os
import sys
from pathlib import Path


def main(report_path: Path) -> int:
    """Print the verdict and return the exit code."""
    if not report_path.is_file():
        print(f"Cross-tenant leak check FAILED: {report_path} is missing, so no tests reported.")
        return 1
    report = json.loads(report_path.read_text(encoding="utf-8"))
    leaks, probes = report["leaks"], report["probes"]
    passed = leaks == 0 and probes > 0
    line = f"Cross-tenant leaks: {leaks} in {probes} probes ({'PASS' if passed else 'FAIL'})"

    print(line)
    for probe, count in report["leaks_by_probe"].items():
        print(f"  {probe}: {count} foreign rows")
    if probes == 0:
        print("  No probes ran: the isolation tests were skipped or never collected.")

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as file:
            file.write(f"\n**{line}**\n")
    return 0 if passed else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python scripts/check_leaks.py <report.json>")
    sys.exit(main(Path(sys.argv[1])))
