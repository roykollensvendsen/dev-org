"""The loop runs only as many lanes as the machine holds (issue #352).

Two deliveries on a machine too small for two make both fail. These tests
pin the count: cores per test workers, free memory and free disk against a
named minimum per delivery, never fewer than one lane, and a ``loop.no_place``
event when the machine, not the limit, is what is full.
"""

from __future__ import annotations

import tempfile
import threading
from pathlib import Path

import pytest
from tests.test_board_loop import issue

from dev_org.core.board_loop import BoardLoop
from dev_org.core.limits import LimitsError, lane_refusal, lanes_for, lanes_line, parse_limits
from dev_org.core.places import Places
from dev_org.runtime import capacity
from dev_org.runtime.capacity import Machine, count_places, default_minimums, minimums_from

_GIB = 1024**3
SMALL = Machine(cores=1, free_memory=64 * _GIB, free_disk={"scratch": 1 * _GIB})
LARGE = Machine(cores=16, free_memory=64 * _GIB, free_disk={"/work": 500 * _GIB, "scratch": 500 * _GIB})


def test_a_small_machine_counts_one_lane_and_names_the_short_resource():
    """AC3: one core and little disk give one lane, never zero."""
    places = count_places(SMALL)
    assert places.count == 1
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


# -- issue #1102: measured minimums, settable, and in-flight room added back --

_TMP = tempfile.gettempdir()  # /tmp on the machine of issue #1102
_TMP_16G_7G_FREE = Machine(cores=16, free_memory=14 * _GIB, free_disk={"/work": 200 * _GIB, _TMP: 7 * _GIB})


def _measured() -> capacity.Minimums:
    return capacity.minimums_from(parse_limits(""), Path("/work"), Path(_TMP))


def test_a_16_gib_tmp_with_7_gib_free_allows_more_than_one_delivery():
    """AC1/AC3: the measured minimums let a 7 GiB free /tmp hold more than one delivery."""
    places = count_places(_TMP_16G_7G_FREE, _measured())
    assert places.count > 1
    assert lanes_for(places, 4) > 1


def test_the_minimums_come_from_the_measured_defaults_in_limits():
    """AC1: the defaults are the documented measured figures, not the old 5 GiB guess."""
    measured = _measured()
    assert measured.disk_for(_TMP) == capacity.MIN_TEMP_PER_DELIVERY < 5 * _GIB
    assert measured.disk_for("/work") == capacity.MIN_DISK_PER_DELIVERY
    assert measured.memory == capacity.MIN_MEMORY_PER_DELIVERY


def test_a_limits_setting_overrides_the_minimum():
    """AC1/AC3: ``temp_per_delivery`` under ``[limits]`` sets the temporary folder's minimum."""
    strict = parse_limits('[limits]\ntemp_per_delivery = "7G"\nmemory_per_delivery = "512M"\n')
    assert strict.memory_per_delivery == 512 * 1024**2
    places = count_places(_TMP_16G_7G_FREE, capacity.minimums_from(strict, Path("/work"), Path(_TMP)))
    assert (places.count, places.short) == (1, f"disk under {_TMP}")


def test_a_bad_size_in_limits_is_refused():
    """AC1: a size that does not parse names its key."""
    with pytest.raises(LimitsError, match="temp_per_delivery"):
        parse_limits('[limits]\ntemp_per_delivery = "lots"\n')


def test_the_room_in_flight_deliveries_hold_is_added_back():
    """AC2: two running deliveries are not counted against themselves."""
    machine = Machine(cores=64, free_memory=64 * _GIB, free_disk={_TMP: 3 * _GIB})
    assert count_places(machine, _measured()).count == 1
    assert count_places(machine, _measured(), in_flight=2).count == 3


def test_in_flight_counts_a_running_delivery_until_it_ends():
    """AC2: the counter the loop's deliver call is wrapped in tracks what runs now."""
    held = capacity.InFlight()
    seen: list[int] = []
    assert held.wrap(lambda _item: seen.append(held.count()))("x") is None
    assert seen == [1]
    assert held.count() == 0


def test_the_loop_hook_reads_limits_and_in_flight(tmp_path: Path):
    """AC1/AC2: the measuring hook takes the operator's limits and the in-flight count."""
    hook = capacity.machine_places(tmp_path, parse_limits(""), lambda: 1)
    assert isinstance(hook(), Places)


def test_default_minimums_match_the_default_limits(tmp_path: Path) -> None:
    """Without handed-in limits the counter uses the same figures as an empty ``[limits]`` (issue #2229)."""
    temp = tmp_path / "temp"
    assert default_minimums(tmp_path, temp) == minimums_from(parse_limits(""), tmp_path, temp)
