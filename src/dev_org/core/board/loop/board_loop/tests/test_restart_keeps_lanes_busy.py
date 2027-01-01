"""A loop restart keeps the free lanes working (t-GH-1098).

A restart used to wait for every delivery in flight before a fresh loop could
start, so three of four lanes stood idle behind one delivery. Now the old loop
names its in-flight issues through the hand-off and finishes them itself,
while a fresh loop on the new code fills the free lanes and never takes an
issue the old loop still holds.
"""

from __future__ import annotations

import os
import threading
import time
from typing import TYPE_CHECKING

from tests.test_loop_restart_adopts import Recorded, issue

from dev_org.core.board.loop import restart_handoff
from dev_org.core.board.loop.board_loop import BoardLoop

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.model.board.board import BoardIssue


def _wait_for(condition: object, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():  # type: ignore[operator]
            return True
        time.sleep(0.01)
    return False


def _distinct(number: str) -> BoardIssue:
    return issue(number, body=f"- src/file_{number}.py")


def test_fresh_loop_fills_free_lanes_while_the_old_delivery_runs(tmp_path: Path) -> None:
    """One delivery in flight, three free lanes: the fresh loop fills them, never the in-flight one."""
    board = [_distinct(n) for n in ("942", "943", "944", "945", "946")]
    old = Recorded()
    stop_author: list[str | None] = [None]

    def hand_off(issues: list[BoardIssue], lanes: list[str]) -> None:
        restart_handoff.announce([i.external_id for i in issues], root=tmp_path, lanes=lanes)

    old_loop = BoardLoop(
        fetch=lambda: board[:1],
        deliver=old.deliver,
        on_event=old.on_event,
        max_concurrent=4,
        stop_requested=lambda: stop_author[0],
        on_draining=hand_off,
    )
    old_thread = threading.Thread(
        target=lambda: old_loop.run(max_cycles=None, interval_s=0.01, sleep=lambda _s: time.sleep(0.01)),
        daemon=True,
    )
    old_thread.start()
    assert _wait_for(lambda: old.started == ["942"])
    stop_author[0] = "dev-org interrupt"  # the restart asks the old loop to stop
    assert _wait_for(lambda: restart_handoff.held(root=tmp_path) != {})
    assert set(restart_handoff.held(root=tmp_path)) == {"942"}

    fresh = Recorded()
    fresh_loop = BoardLoop(
        fetch=lambda: board,
        deliver=fresh.deliver,
        on_event=fresh.on_event,
        # Four lanes shared with the draining loop's one delivery leave three (issue #2495).
        max_concurrent=4,
        held_issues=lambda: restart_handoff.held(root=tmp_path),
    )
    fresh_thread = threading.Thread(target=lambda: fresh_loop.run(max_cycles=1, interval_s=0), daemon=True)
    fresh_thread.start()
    assert _wait_for(lambda: len(fresh.started) == 3)
    # The old delivery is still running untouched under the loop that started it.
    assert old_thread.is_alive()
    assert "942" not in fresh.started
    assert sorted(fresh.started) == ["943", "944", "945"]

    old.releases["942"].set()
    old_thread.join(timeout=10)
    assert not old_thread.is_alive()
    assert any(kind == "loop.delivered" and p["external_id"] == "942" for kind, p in old.events)
    assert restart_handoff.held(root=tmp_path) == {}  # the hand-off ends with the old loop
    for release in fresh.releases.values():
        release.set()
    fresh_thread.join(timeout=10)


def test_a_hand_off_from_a_dead_loop_holds_nothing(tmp_path: Path) -> None:
    """A file left by a loop that died never holds issues forever."""
    restart_handoff.announce(["942"], root=tmp_path, pid=2**22 + 12345)
    assert restart_handoff.held(root=tmp_path) == {}
    restart_handoff.announce(["942"], root=tmp_path, pid=os.getpid())
    assert restart_handoff.held(root=tmp_path) == {"942": f"draining loop {os.getpid()}"}
