"""The worker's poll loop (spec 03, R15, R17, R23; AC21), with run_once replaced by a script."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest

from support.settings import make_settings
from supportops.jobs.worker import Worker, new_worker_id


class ScriptedRunOnce:
    """Stands in for Worker.run_once: returns (or raises) the scripted results, then False."""

    def __init__(self, *results: bool | Exception) -> None:
        self.results = list(results)
        self.calls = 0

    async def __call__(self) -> bool:
        self.calls += 1
        if not self.results:
            return False
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def make_loop_worker(poll_seconds: int, script: ScriptedRunOnce) -> Worker:
    # No database is touched: run_once, the only method that would use the engine, is replaced.
    engine: Any = None
    worker = Worker(engine, make_settings(worker_poll_seconds=poll_seconds))
    worker.run_once = script  # type: ignore[method-assign]
    return worker


@asynccontextmanager
async def running(worker: Worker) -> AsyncIterator[None]:
    task = asyncio.create_task(worker.run_forever())
    try:
        yield
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def wait_until(condition: Callable[[], bool], within: float = 2.0) -> None:
    """Poll a counter: the loop under test exposes no event to wait on, by design."""
    async with asyncio.timeout(within):
        while not condition():  # noqa: ASYNC110
            await asyncio.sleep(0.01)


async def test_nothing_claimed_waits_for_the_poll_interval() -> None:
    script = ScriptedRunOnce(False)
    async with running(make_loop_worker(1, script)):
        await wait_until(lambda: script.calls == 1)
        await asyncio.sleep(0.5)
        assert script.calls == 1, "polled again before WORKER_POLL_SECONDS"
        await wait_until(lambda: script.calls == 2, within=1.5)


async def test_a_claimed_job_loops_without_sleeping() -> None:
    script = ScriptedRunOnce(True, True, False)
    async with running(make_loop_worker(60, script)):
        await wait_until(lambda: script.calls == 3, within=0.5)


async def test_wake_cuts_the_sleep_short() -> None:
    script = ScriptedRunOnce(False)
    worker = make_loop_worker(60, script)
    async with running(worker):
        await wait_until(lambda: script.calls == 1)
        await asyncio.sleep(0.05)
        assert script.calls == 1
        worker.wake()
        await wait_until(lambda: script.calls == 2, within=0.5)


async def test_a_wake_during_a_job_is_not_lost() -> None:
    worker_box: list[Worker] = []

    class WakesDuringJob(ScriptedRunOnce):
        async def __call__(self) -> bool:
            result = await super().__call__()
            if self.calls == 1:
                worker_box[0].wake()  # an upload arrives while the first poll is running
            return result

    script = WakesDuringJob(False)
    worker = make_loop_worker(60, script)
    worker_box.append(worker)
    async with running(worker):
        await wait_until(lambda: script.calls == 2, within=0.5)


async def test_an_exception_is_logged_and_the_loop_goes_on(
    caplog: pytest.LogCaptureFixture,
) -> None:
    script = ScriptedRunOnce(RuntimeError("database unreachable"), False)
    worker = make_loop_worker(60, script)
    async with running(worker):
        await wait_until(lambda: script.calls == 1)
        await asyncio.sleep(0.05)
        worker.wake()
        await wait_until(lambda: script.calls == 2, within=0.5)

    assert any(record.levelname == "ERROR" and record.exc_info for record in caplog.records), (
        "the exception was logged with its traceback"
    )


def test_worker_ids_differ_within_one_process() -> None:
    assert new_worker_id() != new_worker_id()
