"""The Stats tab never leaves its stats command running once it stops waiting (issue #4986)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from dev_org.entries.tui import stats as stats_tab


def _written(path: Path) -> bool:
    """Whether the stand-in has written its child's process id to ``path`` yet."""
    try:
        return bool(path.read_text().strip())
    except OSError:
        return False


def _spawn_slow_command(child_pid: Path, ready: asyncio.Event) -> Any:
    """A stand-in for the stats command that never answers, with a child of its own like ``gh``.

    The child's process id is written to ``child_pid``; ``ready`` is set once it is there.
    """
    real = asyncio.create_subprocess_exec
    script = f'sleep 30 & echo $! > "{child_pid}"; wait'

    async def spawn(*_argv: object, **kw: Any) -> asyncio.subprocess.Process:
        proc = await real("sh", "-c", script, **kw)
        for _ in range(500):
            if _written(child_pid):
                ready.set()
                break
            await asyncio.sleep(0.01)
        return proc

    return spawn


def _ended(pid: int, within_s: float = 5.0) -> bool:
    """Whether ``pid`` is gone, or only a zombie, within ``within_s`` seconds."""
    deadline = time.monotonic() + within_s
    while time.monotonic() < deadline:
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except OSError:
            return True
        if state in ("Z", "X"):
            return True
        time.sleep(0.05)
    return False


def test_a_timed_out_read_ends_the_stats_command_and_its_child(monkeypatch: Any, tmp_path: Path) -> None:
    child_pid = tmp_path / "child.pid"
    monkeypatch.setattr(asyncio, "create_subprocess_exec", _spawn_slow_command(child_pid, asyncio.Event()))
    monkeypatch.setattr(stats_tab, "READ_TIMEOUT_S", 0.2)
    doc = asyncio.run(stats_tab.read_stats("24h"))
    assert stats_tab.TIMED_OUT in doc
    assert _ended(int(child_pid.read_text()))


def test_a_read_cancelled_by_a_closing_view_ends_the_stats_command_and_its_child(
    monkeypatch: Any, tmp_path: Path
) -> None:
    child_pid = tmp_path / "child.pid"
    ready = asyncio.Event()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", _spawn_slow_command(child_pid, ready))

    async def cancel() -> None:
        task = asyncio.create_task(stats_tab.read_stats("24h"))
        await ready.wait()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(cancel())
    assert _ended(int(child_pid.read_text()))
