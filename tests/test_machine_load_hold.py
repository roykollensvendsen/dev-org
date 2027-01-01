"""A lane waits while the machine is short of memory or busy (issue #4114).

On 25 December four lanes left 10 of 31 GB free at a load of 26 on 12 cores,
while the lane limits allowed ten.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from tests.test_board_loop import issue

from dev_org.adapters.machines.runtime.machine_load import machine_guard, read_load
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.limits import MachineLoad, lane_hold, parse_limits
from dev_org.entries.tui.real_events import event_row

if TYPE_CHECKING:
    from collections.abc import Iterator

_GIB = 1024**3
LIMITS = parse_limits("")
ROOMY = MachineLoad(free_memory=20 * _GIB, load_1m=4.0, cores=12)
SHORT = MachineLoad(free_memory=2 * _GIB, load_1m=26.0, cores=12)


Events = list[tuple[str, dict[str, object]]]


def _loop(readings: Iterator[MachineLoad]) -> tuple[BoardLoop, list[object], Events]:
    started: list[object] = []
    events: list[tuple[str, dict[str, object]]] = []
    loop = BoardLoop(
        fetch=lambda: [issue("1", labels=("prio:1",), body="## Expected files\n- src/m1.py\n")],
        deliver=started.append,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    loop.machine_full = machine_guard(LIMITS, readings.__next__)
    return loop, started, events


def test_short_memory_and_high_load_hold_the_lane_and_name_both_numbers() -> None:
    """AC1: under 3 GB free or a load above the cores starts nothing and writes loop.lane_held."""
    loop, started, events = _loop(iter([SHORT]))
    assert loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0) == 0
    assert not started
    held = [payload for kind, payload in events if kind == "loop.lane_held"]
    assert held
    assert held[0]["free_memory"] == 2 * _GIB
    assert held[0]["load_1m"] == 26.0
    assert "free memory" in str(held[0]["reason"])
    assert "load" in str(held[0]["reason"])


def test_either_limit_alone_holds_and_a_roomy_machine_does_not() -> None:
    """AC1: each limit holds on its own; room on both holds nothing."""
    assert lane_hold(MachineLoad(free_memory=2 * _GIB, load_1m=1.0, cores=12), LIMITS) is not None
    assert lane_hold(MachineLoad(free_memory=20 * _GIB, load_1m=25.0, cores=12), LIMITS) is not None
    assert lane_hold(ROOMY, LIMITS) is None


def test_a_held_lane_starts_at_the_next_look_once_the_machine_has_room() -> None:
    """AC2: the first look is held, the next one with room starts the delivery."""
    loop, started, events = _loop(iter([SHORT, ROOMY, ROOMY, ROOMY]))
    assert loop.run(max_cycles=2, sleep=lambda _s: None, interval_s=0) == 1
    assert started
    assert [kind for kind, _ in events].count("loop.lane_held") == 1


def test_both_limits_are_set_under_limits_in_the_settings() -> None:
    """AC3: free_memory_floor and load_per_core under [limits] change when a lane is held."""
    limits = parse_limits('[limits]\nfree_memory_floor = "1G"\nload_per_core = "3"\n')
    assert limits.free_memory_floor == _GIB
    assert limits.load_per_core == 3
    assert lane_hold(SHORT, limits) is None
    assert LIMITS.free_memory_floor == 3 * _GIB
    assert LIMITS.load_per_core == 2


def test_top_shows_a_held_lane_with_its_reason() -> None:
    """AC3: dev-org top's event list shows loop.lane_held with the reason."""
    payload = lane_hold(SHORT, LIMITS)
    assert payload is not None
    record: dict[str, object] = {
        "event_type": "loop.lane_held",
        "occurred_at": datetime(2026, 12, 25, 8, 50, tzinfo=UTC).isoformat(),
        "payload": {"external_id": "GH-1", **payload},
    }
    row = event_row(record, project="dev-org", zone=UTC)
    assert row is not None
    assert row[1] == "waiting"
    assert row[4].startswith("lane held: free memory")


def test_the_real_machine_reads_memory_load_and_cores() -> None:
    """AC1: the reader gives a reading of this machine."""
    reading = read_load()
    assert reading.cores >= 1
    assert reading.load_1m >= 0
    assert reading.free_memory > 0
