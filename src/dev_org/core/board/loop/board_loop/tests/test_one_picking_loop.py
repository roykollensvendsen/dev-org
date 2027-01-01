"""At most one loop picks new work across a restart (t-GH-1200)."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from typing import TYPE_CHECKING

from dev_org.core.board.loop import loop_handover
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from pathlib import Path


def _issue(number: str) -> BoardIssue:
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        body=(
            "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
            f"## Expected files\n\n- src/x{number}.py\n\n## Depends on\n\n- nothing\n"
        ),
    )


def _sleeper() -> subprocess.Popen[bytes]:
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])


def test_status_lists_each_loop_and_the_watch_starts_none_beside_a_picker(tmp_path: Path) -> None:
    old = _sleeper()
    try:
        assert loop_handover.claim(tmp_path, pid=old.pid) is None
        # A second loop (what the watch would start) is refused while one picks.
        assert loop_handover.claim(tmp_path, pid=os.getpid()) == old.pid
        lines = loop_handover.status_lines(tmp_path)
        assert lines == [f"loop pid {old.pid}: picking, up 0 min"]
        loop_handover.release(tmp_path, pid=old.pid)
        assert loop_handover.claim(tmp_path, pid=os.getpid()) is None
        roles = {loop.pid: loop.role for loop in loop_handover.loops(tmp_path)}
        assert roles == {old.pid: loop_handover.DRAINING, os.getpid(): loop_handover.PICKING}
    finally:
        old.kill()
        old.wait()
    # A dead loop drops out of the list, and its lease never blocks a start.
    assert [loop.pid for loop in loop_handover.loops(tmp_path)] == [os.getpid()]


def test_a_restart_with_a_live_session_leaves_one_picking_loop(tmp_path: Path) -> None:
    """The old loop picks nothing after the restart and exits once its session ends."""
    session_live = threading.Event()
    session_may_end = threading.Event()
    picks: list[tuple[str, str]] = []
    events: list[tuple[str, dict[str, object]]] = []
    marker: list[str] = []
    old_pid, new_proc = os.getpid(), _sleeper()

    def deliver(issue: BoardIssue) -> object:
        picks.append(("old", issue.external_id))
        session_live.set()
        session_may_end.wait(10)
        return None

    assert loop_handover.claim(tmp_path, pid=old_pid) is None
    old = BoardLoop(
        fetch=lambda: [_issue("1199"), _issue("1200")],
        deliver=deliver,
        on_event=lambda kind, payload: events.append((kind, payload)),
        stop_requested=loop_handover.guarded_stop(lambda: next(iter(marker), None), tmp_path, pid=old_pid),
        max_concurrent=1,
    )
    result: list[int] = []
    runner = threading.Thread(target=lambda: result.append(old.run(interval_s=0.01, sleep=lambda _s: None)))
    try:
        runner.start()
        assert session_live.wait(10)
        # The restart: the stop marker, then the watch starts a new loop.
        marker.append("dev-org interrupt")
        threading.Event().wait(0.2)
        picks_at_restart = len(picks)
        holders = set()
        for _ in range(200):
            holders.add(loop_handover.holder(tmp_path))
            if loop_handover.claim(tmp_path, pid=new_proc.pid) is None:
                break
            threading.Event().wait(0.01)
        assert loop_handover.holder(tmp_path) == new_proc.pid
        roles = {loop.pid: loop.role for loop in loop_handover.loops(tmp_path)}
        assert roles == {old_pid: loop_handover.DRAINING, new_proc.pid: loop_handover.PICKING}
        assert runner.is_alive()  # the old loop waits for its live session
        session_may_end.set()
        runner.join(10)
        assert not runner.is_alive()
        events.append((loop_handover.DRAINED_EVENT, loop_handover.drained(tmp_path, pid=old_pid)))
    finally:
        session_may_end.set()
        new_proc.kill()
        new_proc.wait()
    assert holders <= {old_pid, None}  # never two pickers at once
    assert picks[picks_at_restart:] == []  # the replaced loop picked nothing more
    assert (loop_handover.DRAINED_EVENT, {"pid": old_pid}) in events
