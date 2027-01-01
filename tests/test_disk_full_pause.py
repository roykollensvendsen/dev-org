"""A nearly full disk pauses the loop instead of failing attempts (issue #5092).

The floor of free room comes from the ``[limits]`` table; below it the loop
starts nothing and names the folder, the free room and the floor, so no
issue spends an attempt. Once the room is back the next look starts again.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from tests.test_board_loop import issue

from dev_org.adapters.machines.runtime import disk_guard
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.machines.places import parse_limits
from dev_org.service.loop.loop_control import machine_room

if TYPE_CHECKING:
    import pytest

_GIB = 1024**3
WORK = Path("/home/work")


def test_the_disk_floor_is_read_from_the_limits_table() -> None:
    """AC1: ``free_disk_floor`` sets the floor; an absent line keeps 2G."""
    assert parse_limits('[limits]\nfree_disk_floor = "5G"\n').free_disk_floor == 5 * _GIB
    assert parse_limits("").free_disk_floor == 2 * _GIB


def test_a_full_disk_pauses_and_the_loop_starts_again_once_room_is_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC2 and AC3: below the floor nothing starts and one record names it; above, the next look starts."""
    free = {WORK: 3 * _GIB, Path(tempfile.gettempdir()): 50 * _GIB}
    monkeypatch.setattr(disk_guard, "_free_bytes", lambda folder: free[folder])
    monkeypatch.setattr(machine_room.forms, "work_dir", lambda: WORK)
    monkeypatch.setattr(machine_room.forms, "state_dir", lambda: WORK)
    monkeypatch.setattr(machine_room, "database_folder", lambda: None)
    events: list[tuple[str, dict[str, object]]] = []
    started: list[object] = []
    loop = BoardLoop(
        fetch=lambda: [issue("1", labels=("prio:1",), body="## Expected files\n- src/m1.py\n")],
        deliver=started.append,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    loop.disk_low = machine_room.low_disk_check(
        parse_limits('[limits]\nfree_disk_floor = "5G"\n').free_disk_floor
    )
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    assert started == []
    lows = [payload for kind, payload in events if kind == "disk.low"]
    assert lows == [{**lows[0], "folder": str(WORK), "free_gb": 3.0, "minimum_gb": 5.0}]
    free[WORK] = 50 * _GIB
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    assert len(started) == 1
