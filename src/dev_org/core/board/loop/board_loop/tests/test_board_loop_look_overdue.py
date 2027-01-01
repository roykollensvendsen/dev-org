"""The loop says where it is stuck when it stops looking (issue #3274)."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop.look_overdue import LookWatchdog
from dev_org.entries.commands import work

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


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


def _stuck_loop(now: list[float], events: list[tuple[str, dict[str, object]]]) -> BoardLoop:
    """A loop whose main thread blocks in its tick until the watchdog's fresh look has run."""
    retried = threading.Event()

    def emit(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))
        if kind == "loop.look_overdue_retry":
            retried.set()

    def _stand_in_tick_blocks_the_main_thread() -> None:
        now[0] = 1000.0  # the look is far older than three look intervals
        retried.wait(10)

    return BoardLoop(
        fetch=list,
        deliver=lambda _chosen: None,
        on_event=emit,
        clock=lambda: now[0],
        tmux_tick=_stand_in_tick_blocks_the_main_thread,
        max_concurrent=1,
    )


def test_a_loop_blocked_on_its_main_thread_writes_that_frame_and_looks_again(tmp_path: Path) -> None:
    events: list[tuple[str, dict[str, object]]] = []
    loop = _stuck_loop([0.0], events)
    loop.look_dump_path = tmp_path / "loop-look-overdue.txt"
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0.02)
    kinds = [kind for kind, _ in events]
    overdue = dict(events)["loop.look_overdue"]
    assert "_stand_in_tick_blocks_the_main_thread" in str(overdue["stacks"])
    assert overdue["file"] == str(loop.look_dump_path)
    assert "_stand_in_tick_blocks_the_main_thread" in loop.look_dump_path.read_text(encoding="utf-8")
    retry = kinds.index("loop.look_overdue_retry")
    assert kinds.index("loop.look_overdue_retry_started") < kinds.index("loop.no_eligible") < retry
    assert dict(events)["loop.look_overdue_retry"] == {"ran": True, "started": 0}


def test_a_recent_look_writes_nothing() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    assert not _watchdog(events, None, [179.0]).check()
    assert events == []


def test_the_running_loop_dumps_to_its_state_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))
    loop = BoardLoop(fetch=list, deliver=lambda _issue: None)
    work.wire_steps(loop, "owner/repo")
    assert loop.look_dump_path == tmp_path / "loop-look-overdue.txt"
