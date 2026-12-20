"""Counts rows that crossed a tenant or customer boundary, for the CI leak report (R43)."""

import json
from collections.abc import Iterable
from pathlib import Path
from uuid import UUID


class LeakCounter:
    """Collects every isolation probe, so "0 leaks" can be shown next to how much was tested."""

    def __init__(self) -> None:
        self.probes = 0
        self.leaks = 0
        self.leaks_by_probe: dict[str, int] = {}

    def record(self, probe: str, returned_ids: Iterable[UUID], foreign_ids: Iterable[UUID]) -> int:
        """Count one probe and return how many foreign IDs came back, for the test to assert on.

        `foreign_ids` must not be empty: a probe with nothing to leak would always pass.
        """
        foreign = set(foreign_ids)
        if not foreign:
            raise ValueError(f"probe {probe!r} has no foreign IDs, so it can't detect a leak")
        leaked = len(set(returned_ids) & foreign)
        self.probes += 1
        self.leaks += leaked
        if leaked:
            self.leaks_by_probe[probe] = self.leaks_by_probe.get(probe, 0) + leaked
        return leaked

    def write(self, path: Path) -> None:
        """Write the totals for scripts/check_leaks.py."""
        report = {
            "probes": self.probes,
            "leaks": self.leaks,
            "leaks_by_probe": self.leaks_by_probe,
        }
        path.write_text(json.dumps(report), encoding="utf-8")
