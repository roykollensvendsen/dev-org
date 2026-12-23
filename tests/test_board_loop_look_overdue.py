"""The loop says where it is stuck when it stops looking (issue #3274)."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from dev_org.core.board_loop.look_overdue import LookWatchdog

if TYPE_CHECKING:
    from pathlib import Path


def _blocking_stand_in_step(entered: threading.Event, release: threading.Event) -> None:
    entered.set()
    release.wait(10)


def _watchdog(
    events: list[tuple[str, dict[str, object]]], path: Path | None, now: list[float]
) -> LookWatchdog:
    return LookWatchdog(
        clock=lambda: now[0],
        last_look=lambda: 0.0,
        lane_free=lambda: True,
        look=lambda: 1,
        emit=lambda kind, payload: events.append((kind, payload)),
        interval_s=60.0,
        dump_path=path,
    )


def test_overdue_look_writes_the_blocked_step_frame(tmp_path: Path) -> None:
    entered, release = threading.Event(), threading.Event()
    stuck = threading.Thread(target=_blocking_stand_in_step, args=(entered, release), name="stand-in-main")
    stuck.start()
    entered.wait(5)
    events: list[tuple[str, dict[str, object]]] = []
    now = [181.0]
    try:
        assert _watchdog(events, tmp_path / "look-overdue.txt", now).check()
    finally:
        release.set()
        stuck.join()
    kind, payload = events[0]
    assert kind == "loop.look_overdue"
    assert "_blocking_stand_in_step" in str(payload["stacks"])
    assert "_blocking_stand_in_step" in (tmp_path / "look-overdue.txt").read_text(encoding="utf-8")


def test_overdue_look_starts_a_fresh_look_and_says_it_ran() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    watchdog = _watchdog(events, None, [181.0])
    assert watchdog.check()
    assert [k for k, _ in events] == [
        "loop.look_overdue",
        "loop.look_overdue_retry_started",
        "loop.look_overdue_retry",
    ]
    assert events[-1][1] == {"ran": True, "started": 1}
    assert not watchdog.check()  # one dump per stuck look, not one per poll


def test_a_recent_look_writes_nothing() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    assert not _watchdog(events, None, [179.0]).check()
    assert events == []
