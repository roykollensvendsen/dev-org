"""Issue #4169: a busy but healthy machine no longer holds the loop's lanes.

On 26 December 9 lanes stood 36% busy. The machine hold of issue #4114 kept a
lane waiting once the one-minute load passed one per core, which deliveries
running their tests reach on a healthy machine. The default is now two per core.
"""

from __future__ import annotations

from tests.test_board_loop import issue

from dev_org.adapters.machines.runtime.machine_load import machine_guard
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.limits import MachineLoad, parse_limits

_GIB = 1024**3
#: Three deliveries running their tests on 12 cores, with memory to spare.
BUSY = MachineLoad(free_memory=12 * _GIB, load_1m=18.0, cores=12)


def test_a_busy_but_healthy_machine_starts_the_next_delivery() -> None:
    started: list[object] = []
    events: list[str] = []
    loop = BoardLoop(
        fetch=lambda: [issue("1", labels=("prio:1",), body="## Expected files\n- src/m1.py\n")],
        deliver=started.append,
        on_event=lambda kind, _payload: events.append(kind),
    )
    loop.machine_full = machine_guard(parse_limits(""), lambda: BUSY)

    assert loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0) == 1
    assert started
    assert "loop.lane_held" not in events
