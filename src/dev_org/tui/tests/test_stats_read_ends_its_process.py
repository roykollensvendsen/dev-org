"""The Stats tab never leaves its stats command running once it stops waiting (issue #4986)."""

from __future__ import annotations

import asyncio
from typing import Any

from dev_org.tui import stats as stats_tab


def _spawn_sleep(started: list[asyncio.subprocess.Process], ready: asyncio.Event | None = None) -> Any:
    """A stand-in for the stats command that never answers: ``sleep 30``."""
    real = asyncio.create_subprocess_exec

    async def spawn(*_argv: object, **kw: Any) -> asyncio.subprocess.Process:
        proc = await real("sleep", "30", **kw)
        started.append(proc)
        if ready is not None:
            ready.set()
        return proc

    return spawn


def test_a_timed_out_read_ends_the_stats_command(monkeypatch: Any) -> None:
    started: list[asyncio.subprocess.Process] = []
    monkeypatch.setattr(asyncio, "create_subprocess_exec", _spawn_sleep(started))
    monkeypatch.setattr(stats_tab, "READ_TIMEOUT_S", 0.2)

    async def read() -> int | None:
        doc = await stats_tab.read_stats("24h")
        assert stats_tab.TIMED_OUT in doc
        return await asyncio.wait_for(started[0].wait(), timeout=5)

    assert asyncio.run(read()) is not None


def test_a_read_cancelled_by_a_closing_view_ends_the_stats_command(monkeypatch: Any) -> None:
    started: list[asyncio.subprocess.Process] = []
    ready = asyncio.Event()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", _spawn_sleep(started, ready))

    async def cancel() -> int | None:
        task = asyncio.create_task(stats_tab.read_stats("24h"))
        await ready.wait()
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return await asyncio.wait_for(started[0].wait(), timeout=5)

    assert asyncio.run(cancel()) is not None
