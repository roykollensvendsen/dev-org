"""The loop runs only as many lanes as the machine holds (issue #352).

Two deliveries on a machine too small for two make both fail. These tests
pin the count: cores per test workers, free memory and free disk against a
named minimum per delivery, never fewer than one lane, and a ``loop.no_place``
event when the machine, not the limit, is what is full.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from tests.test_board_loop import issue

from dev_org.core.board_loop import BoardLoop
from dev_org.core.limits import Places, lane_refusal, lanes_for, lanes_line
from dev_org.runtime import capacity
from dev_org.runtime.capacity import Machine, count_places

if TYPE_CHECKING:
    from pathlib import Path

_GIB = 1024**3
SMALL = Machine(cores=1, free_memory=64 * _GIB, free_disk={"scratch": 1 * _GIB})
LARGE = Machine(cores=16, free_memory=64 * _GIB, free_disk={"/work": 500 * _GIB, "scratch": 500 * _GIB})


def test_a_small_machine_counts_one_lane_and_names_the_short_resource():
    """AC3: one core and little disk give one lane, never zero."""
    places = count_places(SMALL)
    assert places.count == 0
    assert places.short in {"cores", "disk under scratch"}
    assert lanes_for(places, 2) == 1
    assert "set by" in lanes_line(places, 2)
    assert places.short in lanes_line(places, 2)


def test_a_large_machine_keeps_two_lanes():
    """AC3: a large machine is limited by running_at_once, not by itself."""
    places = count_places(LARGE)
    assert places.count >= 2
    assert lanes_for(places, 2) == 2
    assert lanes_line(places, 2) == "2 lane(s), set by running_at_once"


def test_each_resource_is_counted_against_its_named_minimum():
    """AC1: cores divide by the test workers, memory and disk by their minimums."""
    machine = Machine(
        cores=3 * capacity.TEST_WORKERS_PER_DELIVERY,
        free_memory=2 * capacity.MIN_MEMORY_PER_DELIVERY,
        free_disk={"scratch": 5 * capacity.MIN_DISK_PER_DELIVERY},
    )
    places = count_places(machine)
    assert (places.count, places.short) == (2, "memory")


def test_the_real_machine_can_be_read(tmp_path: Path):
    """AC1: reading the real machine yields a count for every resource folder."""
    machine = capacity.read_machine([tmp_path / "not-yet", tmp_path])
    assert machine.cores >= 1
    assert set(machine.free_disk) == {str(tmp_path / "not-yet"), str(tmp_path)}
    assert isinstance(capacity.machine_places(tmp_path)(), Places)


def test_a_full_machine_refuses_with_no_place_but_a_full_limit_skips():
    """AC2: the machine being full is told apart from the limit being reached."""
    small = count_places(SMALL)
    kind, payload = lane_refusal(small, {"external_id": "7"}, running=1, running_at_once=2) or ("", {})
    assert kind == "loop.no_place"
    assert payload["resource"] == small.short
    assert payload["free"] == small.free
    assert lane_refusal(small, {}, running=0, running_at_once=2) is None
    refusal = lane_refusal(count_places(LARGE), {}, running=2, running_at_once=2)
    assert refusal is not None
    assert refusal[0] == "loop.skipped"


def _run_two_cycles(machine: Machine) -> tuple[int, list[tuple[str, dict[str, object]]]]:
    release = threading.Event()
    events: list[tuple[str, dict[str, object]]] = []
    board = [issue(str(n), labels=("prio:1",), body=f"## Expected files\n- src/m{n}.py\n") for n in (1, 2)]
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=lambda _chosen: release.wait(timeout=5),
        on_event=lambda kind, payload: events.append((kind, payload)),
        max_concurrent=2,
        places=lambda: count_places(machine),
    )
    threading.Timer(1.0, release.set).start()
    starts = loop.run(max_cycles=2, sleep=lambda _s: None, interval_s=0)
    return starts, events


def test_the_loop_on_a_small_machine_starts_one_and_writes_no_place():
    """AC2/AC3: a stand-in small machine runs one lane; the next pick writes loop.no_place."""
    starts, events = _run_two_cycles(SMALL)
    assert starts == 1
    no_place = [payload for kind, payload in events if kind == "loop.no_place"]
    assert len(no_place) == 1
    assert no_place[0]["resource"] == count_places(SMALL).short


def test_the_loop_on_a_large_machine_starts_two():
    """AC3: a stand-in large machine keeps both lanes."""
    starts, events = _run_two_cycles(LARGE)
    assert starts == 2
    assert not [kind for kind, _ in events if kind == "loop.no_place"]
