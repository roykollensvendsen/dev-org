"""The loop watches the database's disk as it does the work disk (issue #4119).

On 25.12 the root disk under the database filled, the database crashed, and
the loop kept starting deliveries because it only watched the work disk.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from tests.test_board_loop import issue

from dev_org.adapters.machines.runtime import disk_guard
from dev_org.core.board.loop.board_loop import BoardLoop

if TYPE_CHECKING:
    import pytest

_GIB = 1024**3
WORK = Path("/home/work")
DATABASE = Path("/var/lib/postgres/data")


def test_a_full_database_disk_holds_new_deliveries_and_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC1: room on the work disk, 1 GB on the database disk: no start, disk.low names it."""
    free = {WORK: 50 * _GIB, Path(tempfile.gettempdir()): 50 * _GIB, DATABASE: _GIB}
    monkeypatch.setattr(disk_guard, "_free_bytes", lambda folder: free[folder])
    events: list[tuple[str, dict[str, object]]] = []
    started: list[object] = []
    loop = BoardLoop(
        fetch=lambda: [issue("1", labels=("prio:1",), body="## Expected files\n- src/m1.py\n")],
        deliver=started.append,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    loop.disk_low = disk_guard.disk_guard(WORK, database=DATABASE)
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    assert started == []
    low = dict(events)["disk.low"]
    assert low["folder"] == str(DATABASE)
    assert low["free_gb"] == 1.0


def test_the_configured_database_folder_wins() -> None:
    """AC1: the folder named in the setting is the one watched."""
    assert disk_guard.database_folder({"DEVORG_PG_DATA": "/srv/pg"}) == Path("/srv/pg")
