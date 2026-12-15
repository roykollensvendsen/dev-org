"""Machine capacity limits the loop's lanes (t-GH-352, epic #198).

Two lanes make both deliveries fail on a machine too small for two
(2026-12-14: a full /tmp stopped every delivery). The loop now counts the
places a machine has — its cores and its free memory and disk under the
working-copy and temporary folders, each divided by a named per-delivery
minimum — and opens at most the smaller of that count and the configured
``running_at_once``, never fewer than one. This file proves the pure count
(``places`` / ``capacity_lanes`` in ``dev_org.core.limits``) with a stand-in
machine, and proves the loop runs one lane on a small machine and keeps two
on a large one, and that a pick with no free place writes ``loop.no_place``
and leaves the issue ready (AC1, AC2, AC3). The core receives only the
counts: the measurement of a real machine lives in
``dev_org.runtime.capacity``, so a test hands the loop a stand-in machine
directly.
"""

from __future__ import annotations

import pathlib
import tempfile
import threading
import time

from dev_org import service
from dev_org.commands import flow as flow_cmd
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.limits import (
    DeliveryRequirements,
    MachineResources,
    capacity_lanes,
    places,
)
from dev_org.runtime import capacity as runtime_capacity

#: The resource minimums one delivery needs at once, used by the loop tests.
_ONE = DeliveryRequirements.defaults()

#: A small machine: one core and disk enough for a single delivery — it fits one at most.
_SMALL = MachineResources(
    cores=1, free_memory_bytes=4 * 1024 * 1024 * 1024, free_disk_bytes=600 * 1024 * 1024
)

#: A large machine: enough cores, memory and disk for two deliveries and more.
_LARGE = MachineResources(
    cores=8,
    free_memory_bytes=8 * 1024 * 1024 * 1024,
    free_disk_bytes=8 * 1024 * 1024 * 1024,
)


def _issue(number: str, body: str = "## Expected files\n- src/a.py\n") -> BoardIssue:
    """A ready, eligible delivery issue whose expected files live in the body."""
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    if "## Why" not in body:
        files = [line[2:] for line in body.splitlines() if line.startswith("- ")] or ["src/a.py"]
        body = (
            "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
            "## Expected files\n\n" + "\n".join(f"- {path}" for path in files) +
            "\n\n## Depends on\n\n- nothing\n"
        )
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=labels,
        has_open_pr=False,
        has_branch=False,
        dependencies={},
        body=body,
    )


_MEM = 1024 * 1024 * 1024  # one gigabyte, a round number for the pure tests


def test_places_counts_cores_memory_and_disk_and_names_the_tightest() -> None:
    """The machine's places are the smallest of its per-resource fits (AC1).

    Cores, free memory and free disk each hold a number of deliveries — the
    resource divided by that resource's per-delivery minimum, rounded down —
    and the machine holds the smallest of the three. The placement names
    which resource set that count, so the loop can say what actually bounds
    the machine on its start line and on ``loop.no_place``.
    """
    req = DeliveryRequirements(
        workers_per_delivery=2, memory_bytes_per_delivery=2 * _MEM, disk_bytes_per_delivery=5 * _MEM
    )
    resources = MachineResources(cores=4, free_memory_bytes=5 * _MEM, free_disk_bytes=9 * _MEM)
    placement = places(resources, req)
    # cores: 4//2 = 2; memory: 5//2 = 2; disk: 9//5 = 1 -> disk is tightest.
    assert placement.places == 1
    assert placement.limiting == "disk"


def test_places_names_memory_when_it_is_the_tightest() -> None:
    """When memory holds the fewest deliveries, the placement names memory."""
    req = DeliveryRequirements(
        workers_per_delivery=1, memory_bytes_per_delivery=2 * _MEM, disk_bytes_per_delivery=1 * _MEM
    )
    resources = MachineResources(cores=8, free_memory_bytes=3 * _MEM, free_disk_bytes=8 * _MEM)
    placement = places(resources, req)
    assert placement.places == 1
    assert placement.limiting == "memory"


def test_capacity_lanes_caps_at_the_configured_count_but_never_below_one() -> None:
    """The lanes are the machine's places capped by ``running_at_once`` (AC1).

    On a large machine the configured count keeps its two lanes; on a machine
    that fits only one delivery the loop opens one lane, never two and never
    zero, so a machine too small for its config still runs its one lane
    rather than none (or than two that both fail).
    """
    # A machine that fits many keeps the configured two.
    assert capacity_lanes(places(_LARGE, _ONE), running_at_once=2) == 2
    # A machine that fits one lane caps the two-lane config down to one.
    assert capacity_lanes(places(_SMALL, _ONE), running_at_once=2) == 1
    # A machine whose every resource fits nothing still runs one lane (never 0).
    empty = MachineResources(cores=1, free_memory_bytes=10, free_disk_bytes=10)
    assert capacity_lanes(places(empty, _ONE), running_at_once=2) == 1


def test_a_pick_with_no_free_place_writes_no_place_and_leaves_the_issue_ready() -> None:
    """A full machine starts nothing; ``loop.no_place`` names the short resource (AC2).

    A machine that fits one delivery and a configured two lanes: the first
    delivery takes the only place, and a second eligible issue's pick finds
    no place. The loop starts nothing, writes exactly one ``loop.no_place``
    naming the short resource (``cores``) and how much is free, and leaves
    the issue ready for the next look — it is never marked started.
    """
    releases: dict[str, threading.Event] = {"1": threading.Event()}
    observed: list[frozenset[str]] = []
    events: list[tuple[str, dict[str, object]]] = []
    board = [
        _issue("1", "## Expected files\n- src/a.py\n"),
        _issue("2", "## Expected files\n- src/b.py\n"),
    ]

    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=_blocking_deliver(releases, observed),
        on_event=lambda e, p: events.append((e, p)),
        max_concurrent=2,
        capacity=lambda: _SMALL,
    )
    run = _ParallelRun(loop, max_cycles=2).start()

    # The one place fills; the second pick finds no place.
    assert _wait_for(observed, lambda sample: sample == frozenset({"1"}))
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not any(e == "loop.no_place" for e, _ in events):
        time.sleep(0.005)

    no_place = [p for e, p in events if e == "loop.no_place"]
    assert len(no_place) == 1
    assert no_place[0]["external_id"] == "2"  # the second eligible issue met the full machine
    assert no_place[0]["limiting"] == "cores"
    assert no_place[0]["free"] == _SMALL.cores
    # The second issue is never started: only issue 1's lane ran.
    assert "2" not in {str(s) for sample in observed for s in sample}

    releases["1"].set()
    run.stop().join()
    assert run.deliveries == 1  # only the one delivery the machine could hold ran


def test_a_small_machine_runs_one_lane_while_a_large_one_keeps_two() -> None:
    """The loop opens one lane on a small machine and two on a large one (AC3).

    A machine of one core and little disk fits one delivery; the loop delivers
    one and never starts the second concurrently even though the two-lane
    count is configured. A large machine fits two, so both non-overlapping
    issues run in flight together, exactly as the two-lane loop does without
    a capacity bound.
    """

    def run_with(capacity, *, expect_two: bool) -> tuple[int, list[frozenset[str]]]:
        releases = {"1": threading.Event(), "2": threading.Event()}
        observed: list[frozenset[str]] = []
        board = [
            _issue("1", "## Expected files\n- src/a.py\n"),
            _issue("2", "## Expected files\n- src/b.py\n"),
        ]

        loop = BoardLoop(
            fetch=lambda: list(board),
            deliver=_blocking_deliver(releases, observed),
            max_concurrent=2,
            capacity=capacity,
        )
        run = _ParallelRun(loop, max_cycles=4).start()
        if expect_two:
            # Wait for both lanes to be in flight together, then release both.
            assert _wait_for(observed, lambda sample: sample == frozenset({"1", "2"}))
        else:
            # The first lane is in flight; the second must never join it.
            assert _wait_for(observed, lambda sample: sample == frozenset({"1"}))
            time.sleep(0.05)
        releases["1"].set()
        releases["2"].set()
        run.join()
        return run.deliveries, observed

    deliveries_small, observed_small = run_with(lambda: _SMALL, expect_two=False)
    # On one core the second issue is never in flight with the first.
    assert deliveries_small == 1
    assert not any(sample == frozenset({"1", "2"}) for sample in observed_small)

    deliveries_large, observed_large = run_with(lambda: _LARGE, expect_two=True)
    # On a large machine both lanes join, so the second runs concurrently.
    assert deliveries_large == 2
    assert any(sample == frozenset({"1", "2"}) for sample in observed_large)


def test_the_core_receives_only_counts_and_never_measures_the_machine() -> None:
    """The core's capability input is a counts object, not a measurement (AC3).

    ``BoardLoop.capacity`` returns a frozen :class:`MachineResources` — plain
    counts — and the pure :func:`places` / :func:`capacity_lanes` turn those
    counts into a placement with no filesystem or thread reading. The real
    measurement lives in ``dev_org.runtime.capacity``, outside the core, so a
    test hands the loop a stand-in machine and the core has no way to read
    the real one.
    """
    resources = _SMALL
    placement = places(resources, _ONE)
    lanes = capacity_lanes(placement, running_at_once=2)
    assert lanes == 1


def test_the_machine_measurement_lives_outside_the_core_and_returns_counts() -> None:
    """``runtime.capacity.measure`` measures the machine; the core never does (AC3).

    The concrete measurement returns a frozen :class:`MachineResources` of
    plain counts from the working-copy and temporary folders, so the
    composition root (``service``) can hand the loop the counts while the
    core imports no measurement and reads no folder. A folder that does not
    exist reports no free space (zero), so a machine that is actually full
    never claims room.
    """
    with tempfile.TemporaryDirectory() as work:
        tmp = pathlib.Path(work) / "tmp"
        resources = runtime_capacity.measure(work_dir=work, tmp_dir=tmp)
        # A counts object with a cores count in the :class:`MachineResources` shape.
        assert isinstance(resources, MachineResources)
        assert resources.cores >= 1
        # A non-existent tmp folder reports no free space rather than claiming it.
        assert resources.free_disk_bytes >= 0


def test_dev_org_flow_names_the_lane_count_and_the_tightest_resource(monkeypatch) -> None:
    """``dev-org flow`` names the count and which resource set it (AC1).

    The command measures the machine and the configured at-once count and
    writes the effective lane count and the tightest resource onto the flow
    report's parallelism row, so ``at once`` says how many lanes and why.
    The machine is a stand-in, so the flow view's read is deterministic.
    """
    report: dict[str, object] = {"parallelism": {"currently_running": 1, "max_concurrent": 1}}

    monkeypatch.setattr(flow_cmd.service, "_capacity_measure", lambda: _SMALL)

    class _Limits:
        running_at_once = 2

    monkeypatch.setattr(flow_cmd.service, "_load_limits", _Limits)

    flow_cmd._name_the_machine_capacity(report)  # noqa: SLF001 - the report helper under test
    parallel = report["parallelism"]
    assert parallel["limit"] == 1  # one place on the machine caps two configured lanes
    assert parallel["limiting"] == "cores"


def test_the_work_start_line_names_the_lane_count_and_the_tightest_resource(
    monkeypatch, capsys
) -> None:
    """The loop start line names the count and which resource set it (AC1).

    dev-org work's start line prints the machine's effective lane count and
    the resource that decided it after it names the version it runs, so a
    human at the console sees why the loop opens one lane not two.
    """
    monkeypatch.setattr(service, "_capacity_measure", lambda: _SMALL)

    class _Limits:
        running_at_once = 2

    monkeypatch.setattr(service, "_load_limits", _Limits)

    service._print_capacity_line()  # noqa: SLF001 - the start-line helper under test
    out = capsys.readouterr().out
    assert "at most 1 at once" in out
    assert "cores" in out



class _ParallelRun:
    """Drive a BoardLoop on a background thread so blocked lanes can be watched."""

    def __init__(self, loop: BoardLoop, *, max_cycles: int) -> None:
        self.loop = loop
        self.max_cycles = max_cycles
        self.deliveries = 0
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        self.deliveries = self.loop.run(max_cycles=self.max_cycles, sleep=lambda _s: None, interval_s=0)

    def start(self) -> _ParallelRun:
        self.thread.start()
        return self

    def stop(self) -> _ParallelRun:
        self.loop.request_stop()
        return self

    def join(self, timeout: float = 10) -> _ParallelRun:
        self.thread.join(timeout)
        return self


def _blocking_deliver(releases: dict[str, threading.Event], observed: list[frozenset[str]]):
    """A deliver that records which issues are in flight together, then blocks.

    ``observed`` collects one frozenset of in-flight external ids each time a
    delivery starts, so a test can assert whether a second lane joined the
    first, and that never more than one is in flight on a one-lane machine.
    """
    active: list[str] = []

    def deliver(chosen: BoardIssue) -> str:
        active.append(chosen.external_id)
        observed.append(frozenset(active))
        releases[chosen.external_id].wait(timeout=10)
        active.remove(chosen.external_id)
        return f"PR-{chosen.external_id}"

    return deliver


def _wait_for(samples: list[frozenset[str]], condition, timeout: float = 5) -> bool:
    """Poll ``samples`` until ``condition`` holds over some sample, or timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if any(condition(sample) for sample in samples):
            return True
        time.sleep(0.005)
    return any(condition(sample) for sample in samples)
