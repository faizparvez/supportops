"""Window maths for rate counters: UTC floors and rounded-up waits (spec 04, R24, R25)."""

from datetime import UTC, datetime, timedelta, timezone

from supportops.ratelimit.counters import seconds_until, window_start


def test_an_hour_window_starts_on_the_hour() -> None:
    now = datetime(2026, 12, 22, 13, 47, 5, 123, tzinfo=UTC)

    assert window_start(now, timedelta(hours=1)) == datetime(2026, 12, 22, 13, tzinfo=UTC)


def test_a_day_window_starts_at_utc_midnight() -> None:
    now = datetime(2026, 12, 22, 23, 59, 59, tzinfo=UTC)

    assert window_start(now, timedelta(days=1)) == datetime(2026, 12, 22, tzinfo=UTC)


def test_a_15_minute_window_floors_to_the_quarter_hour() -> None:
    now = datetime(2026, 12, 22, 13, 44, 59, tzinfo=UTC)

    assert window_start(now, timedelta(minutes=15)) == datetime(2026, 12, 22, 13, 30, tzinfo=UTC)


def test_a_time_on_the_boundary_starts_its_own_window() -> None:
    now = datetime(2026, 12, 22, 14, tzinfo=UTC)

    assert window_start(now, timedelta(hours=1)) == now


def test_windows_are_utc_whatever_the_input_zone() -> None:
    # 01:30 at UTC+5 is 20:30 UTC the day before: the day window is that UTC day.
    now = datetime(2026, 12, 23, 1, 30, tzinfo=timezone(timedelta(hours=5)))

    start = window_start(now, timedelta(days=1))

    assert start == datetime(2026, 12, 22, tzinfo=UTC)
    assert start.utcoffset() == timedelta(0)


def test_seconds_until_rounds_up() -> None:
    now = datetime(2026, 12, 22, 13, 59, 58, 500_000, tzinfo=UTC)

    assert seconds_until(datetime(2026, 12, 22, 14, tzinfo=UTC), now) == 2


def test_seconds_until_is_at_least_one() -> None:
    end = datetime(2026, 12, 22, 14, tzinfo=UTC)

    assert seconds_until(end, end) == 1
    assert seconds_until(end, end + timedelta(minutes=5)) == 1
