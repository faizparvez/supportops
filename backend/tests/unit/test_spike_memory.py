from pathlib import Path

from supportops.spike import memory

SAMPLE_STATUS = """Name:\tpython
VmPeak:\t  900000 kB
VmHWM:\t  415744 kB
VmRSS:\t  401408 kB
Threads:\t4
"""


def test_parse_proc_status_reads_kib() -> None:
    assert memory.parse_proc_status_kib(SAMPLE_STATUS, "VmRSS") == 401408
    assert memory.parse_proc_status_kib(SAMPLE_STATUS, "VmHWM") == 415744


def test_parse_proc_status_missing_key_is_none() -> None:
    assert memory.parse_proc_status_kib(SAMPLE_STATUS, "VmSwap") is None


def test_parse_proc_status_does_not_match_prefix() -> None:
    # "VmRSS" must not match a hypothetical "VmRSSx" line.
    assert memory.parse_proc_status_kib("VmRSSx:\t10 kB\n", "VmRSS") is None


def test_rss_readers_convert_kib_to_mib(tmp_path: Path) -> None:
    status = tmp_path / "status"
    status.write_text(SAMPLE_STATUS, encoding="utf-8")

    assert memory.rss_mib(status) == 392.0  # 401408 / 1024
    assert memory.peak_rss_mib(status) == 406.0  # 415744 / 1024


def test_rss_readers_round_to_one_decimal(tmp_path: Path) -> None:
    status = tmp_path / "status"
    status.write_text("VmRSS:\t1000 kB\n", encoding="utf-8")

    assert memory.rss_mib(status) == 1.0  # 0.9765... -> 1.0


def test_rss_readers_missing_path_is_none(tmp_path: Path) -> None:
    assert memory.rss_mib(tmp_path / "nope") is None
    assert memory.peak_rss_mib(tmp_path / "nope") is None


def test_cgroup_converts_bytes_to_mib(tmp_path: Path) -> None:
    (tmp_path / "memory.max").write_text("536870912\n", encoding="utf-8")
    (tmp_path / "memory.current").write_text("1572864\n", encoding="utf-8")

    assert memory.cgroup_mib("memory.max", tmp_path) == 512.0
    assert memory.cgroup_mib("memory.current", tmp_path) == 1.5


def test_cgroup_max_is_none(tmp_path: Path) -> None:
    (tmp_path / "memory.max").write_text("max\n", encoding="utf-8")

    assert memory.cgroup_mib("memory.max", tmp_path) is None


def test_cgroup_missing_or_garbage_is_none(tmp_path: Path) -> None:
    (tmp_path / "memory.peak").write_text("not-a-number\n", encoding="utf-8")

    assert memory.cgroup_mib("memory.current", tmp_path) is None
    assert memory.cgroup_mib("memory.peak", tmp_path) is None
