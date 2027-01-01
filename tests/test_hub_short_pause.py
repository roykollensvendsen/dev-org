"""A full disk pauses the loop under the reason hub_short, and room back resumes it (DEL-R50, issue #5465)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from tests.test_board_loop import issue

from dev_org.adapters.machines.runtime.disk_guard import low_disk
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.log.log import PAUSE_WORDS
from dev_org.core.observe.views.views.needs import short_disk_lines

if TYPE_CHECKING:
    from dev_org.model.board.board import BoardIssue

_GIB = 1024**3
_WORK = Path("/srv/work")
_FLOOR = 5 * _GIB


class _Hub:
    """A loop with three ready issues on a hub whose free room the test changes."""

    def __init__(self) -> None:
        self.free = {_WORK: 2 * _GIB}
        self.now = 0.0
        self.started: list[BoardIssue] = []
        self.events: list[tuple[str, dict[str, object]]] = []
        issues = [
            issue(str(n), labels=("prio:1",), body=f"## Expected files\n- src/m{n}.py\n") for n in (1, 2, 3)
        ]
        self.loop = BoardLoop(
            fetch=lambda: issues,
            deliver=self.started.append,
            on_event=lambda kind, payload: self.events.append((kind, payload)),
            clock=lambda: self.now,
        )
        self.loop.disk_low = lambda: low_disk([_WORK], minimum=_FLOOR, free_bytes=self.free.get)

    def look(self, times: int = 1) -> None:
        self.loop.run(max_cycles=times, sleep=lambda _s: None, interval_s=0)

    def named(self, kind: str) -> list[dict[str, object]]:
        return [payload for name, payload in self.events if name == kind]


def test_a_full_disk_writes_one_pause_with_the_reason_hub_short() -> None:
    """AC1: three looks on a full disk write one pause naming folder, room and floor, and start nothing."""
    hub = _Hub()
    hub.look(times=3)
    assert hub.started == []
    assert hub.named("loop.paused") == [
        {
            "reason": "hub_short",
            "folder": str(_WORK),
            "free_bytes": 2 * _GIB,
            "floor_bytes": _FLOOR,
            "short_bytes": 3 * _GIB,
            "resumes": None,
        }
    ]
    assert len(hub.named("disk.low")) == 1  # the shortage is no longer repeated on every look


def test_room_back_resumes_once_and_a_new_shortage_pauses_again() -> None:
    """AC2: the first look with room resumes once and starts work; a new shortage pauses again."""
    hub = _Hub()
    hub.look()
    hub.now, hub.free[_WORK] = 120.0, 50 * _GIB
    hub.look(times=2)
    assert hub.named("loop.resumed") == [{"paused_s": 120, "by": "room_back", "folder": str(_WORK)}]
    assert hub.started
    kinds = [name for name, _ in hub.events]
    assert kinds.index("loop.paused") < kinds.index("loop.resumed") < kinds.index("loop.picked")
    hub.free[_WORK] = _GIB
    hub.look()
    assert len(hub.named("loop.paused")) == 2
    assert len(hub.named("loop.resumed")) == 1


def test_status_names_the_short_disk_while_the_loop_is_paused() -> None:
    """AC3: hub_short has log words, and NEEDS YOU names the folder and the room short while paused."""
    assert "hub_short" in PAUSE_WORDS
    hub = _Hub()
    hub.look()
    records = [{"event_type": kind, "payload": payload} for kind, payload in hub.events]
    assert short_disk_lines(records) == [
        f"the hub is short of disk room: {_WORK} has 2.0 GB free, 3.0 GB under its 5.0 GB floor"
    ]
    hub.free[_WORK] = 50 * _GIB
    hub.look()
    records = [{"event_type": kind, "payload": payload} for kind, payload in hub.events]
    assert short_disk_lines(records) == []
