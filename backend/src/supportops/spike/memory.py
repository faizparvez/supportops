"""Process and container memory readers (Linux `/proc` and cgroup v2), standard library only.

Every reader returns None instead of raising, so the spike still reports on Windows
(no `/proc`) and on kernels without `memory.peak` (added in Linux 5.19).
"""

from pathlib import Path

PROC_STATUS = Path("/proc/self/status")
CGROUP_DIR = Path("/sys/fs/cgroup")

_KIB_PER_MIB = 1024
_BYTES_PER_MIB = 1024 * 1024


def parse_proc_status_kib(text: str, key: str) -> int | None:
    """Pure parser for `VmRSS:  123456 kB` lines, so it can be unit-tested without Linux."""
    for line in text.splitlines():
        name, sep, rest = line.partition(":")
        if sep and name.strip() == key:
            parts = rest.split()
            if not parts:
                return None
            try:
                return int(parts[0])
            except ValueError:
                return None
    return None


def _proc_status_mib(path: Path, key: str) -> float | None:
    try:
        kib = parse_proc_status_kib(path.read_text(encoding="utf-8"), key)
    except (OSError, ValueError):
        return None
    if kib is None:
        return None
    return round(kib / _KIB_PER_MIB, 1)


def rss_mib(path: Path = PROC_STATUS) -> float | None:
    """Current resident set size (`VmRSS`) in MiB, or None where `/proc` is unavailable."""
    return _proc_status_mib(path, "VmRSS")


def peak_rss_mib(path: Path = PROC_STATUS) -> float | None:
    """Peak resident set size (`VmHWM`) in MiB: what decides the OOM risk (design Q1)."""
    return _proc_status_mib(path, "VmHWM")


def cgroup_mib(name: str, base: Path = CGROUP_DIR) -> float | None:
    """A cgroup v2 file (`memory.current`, `.peak`, `.max`) in MiB; None if missing or `max`."""
    try:
        raw = (base / name).read_text(encoding="utf-8").strip()
        if raw == "max":
            return None
        return round(int(raw) / _BYTES_PER_MIB, 1)
    except (OSError, ValueError):
        return None
