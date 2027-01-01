"""The loop watches the temporary disk as it does the home disk (issue #1882).

On 19 Dec a full ``/tmp`` ended three deliveries with ``Disk quota exceeded``
while the home disk had 77 GB free, and nothing stopped or warned.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from tests.test_board_loop import issue

from dev_org.adapters.machines.runtime import disk_guard
from dev_org.adapters.machines.runtime.disk_guard import low_disk
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.attempts.delivery_upkeep.scratch import SCRATCH_MIN_FREE_BYTES
from dev_org.entries.commands import work

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

_GIB = 1024**3
HOME = Path("/home")
TMP = Path(tempfile.gettempdir())


def _free(by_folder: dict[Path, int]) -> Callable[[Path], int]:
    return lambda folder: by_folder[folder]


def test_a_full_tmp_is_named_while_home_has_room() -> None:
    """AC1: 77 GB free on home and 1 GB on /tmp names /tmp."""
    low = low_disk([HOME, TMP], free_bytes=_free({HOME: 77 * _GIB, TMP: 1 * _GIB}))
    assert low is not None
    assert low["folder"] == str(TMP)
    assert low["free_gb"] == 1.0


def test_a_full_home_is_named_as_before() -> None:
    """AC1: the home disk is still watched."""
    low = low_disk([HOME, TMP], free_bytes=_free({HOME: _GIB, TMP: 10 * _GIB}))
    assert low is not None
    assert low["folder"] == str(HOME)


def test_room_on_both_and_an_unreadable_disk_stop_nothing() -> None:
    """AC1: two disks with room, or a disk that cannot be read, never stop the loop."""
    assert low_disk([HOME, TMP], free_bytes=_free({HOME: 3 * _GIB, TMP: 3 * _GIB})) is None
    assert low_disk([HOME, TMP], free_bytes=lambda _folder: None) is None


def test_the_loop_starts_nothing_and_writes_disk_low_naming_tmp() -> None:
    """AC1: in the loop's own cycle a full /tmp starts no delivery and writes disk.low."""
    started: list[object] = []
    events: list[tuple[str, dict[str, object]]] = []
    loop = BoardLoop(
        fetch=lambda: [issue("1", labels=("prio:1",), body="## Expected files\n- src/m1.py\n")],
        deliver=started.append,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    loop.disk_low = lambda: low_disk([HOME, TMP], free_bytes=_free({HOME: 77 * _GIB, TMP: _GIB}))
    starts = loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    assert starts == 0
    assert not started
    low = [payload for kind, payload in events if kind == "disk.low"]
    assert low
    assert low[0]["folder"] == str(TMP)


def test_the_running_loop_is_given_the_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC1: the loop the work command builds watches the work folder and the temporary disk."""
    watched: list[Path] = []

    def fake_free(folder: Path) -> int:
        watched.append(folder)
        return 10 * _GIB

    monkeypatch.setattr(disk_guard, "_free_bytes", fake_free)
    loop = BoardLoop(fetch=list, deliver=lambda _issue: None)
    work.wire_steps(loop, "owner/repo")
    assert loop.disk_low is not None
    assert loop.disk_low() is None
    assert TMP in watched


def test_the_round_guard_and_the_start_gate_share_one_limit() -> None:
    """AC1: the guard each round stops at the same 2 GB the start-up gate uses."""
    assert disk_guard.MIN_FREE_BYTES == SCRATCH_MIN_FREE_BYTES == 2 * _GIB
