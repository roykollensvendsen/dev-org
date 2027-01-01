"""The loop fills every free lane in one cycle (t-GH-1070).

On 15 December a loop allowed four deliveries never ran more than two: each
cycle started at most one, and the split proposal made a cycle five minutes
long. These tests pin the fix: one cycle fills all free lanes with issues
whose files do not overlap, and the split proposal runs at most once per
30 minutes.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime

import pytest
from tests.test_board_loop import issue

from dev_org.adapters.machines.runtime import capacity
from dev_org.core.board.loop import restart_handoff
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop.engine_lanes import EngineLanes
from dev_org.core.board.loop.board_loop.lanes import overlapping_issues
from dev_org.core.board.loop.limits import lanes_line
from dev_org.core.board.loop.loop_cycle import SPLIT_PROPOSAL_INTERVAL_S, SplitCadence, fill_free_lanes
from dev_org.core.merge.gate.review_retry import Review, ReviewRetry, SentBack
from dev_org.entries.commands.work import engine_lanes_wiring, loop_drain
from dev_org.service import settings
from dev_org.service.delivery import delivery_wiring, engine_choice


def _cycle_on(board, *, max_concurrent: int) -> tuple[int, list[str]]:
    """Run exactly one cycle on ``board`` and return (starts, delivered ids).

    Every delivery is held until the cycle is over, so a lane never frees up
    in the middle of the cycle and the starts count only the free lanes. The
    pause after the cycle lets them go, never a clock: on a busy machine a
    clock ran out mid-cycle, and a freed lane was filled twice (issue #2855).
    """
    release = threading.Event()
    started: list[str] = []
    lock = threading.Lock()
    events: list[tuple[str, dict[str, object]]] = []

    def deliver(chosen):
        with lock:
            started.append(chosen.external_id)
        release.wait(timeout=60)

    def on_event(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    loop = BoardLoop(
        fetch=lambda: list(board), deliver=deliver, on_event=on_event, max_concurrent=max_concurrent
    )

    def cycle_is_over(_seconds: float) -> None:
        loop.request_stop()
        release.set()

    # The loop pauses only between cycles, so a second one is allowed but never begun.
    starts = loop.run(max_cycles=2, sleep=cycle_is_over, interval_s=0)
    lanes = sorted(str(payload["lane"]) for kind, payload in events if kind == "loop.picked")
    assert lanes == ["a", "b", "c", "d"][:starts]
    return starts, sorted(started)


def test_one_cycle_starts_four_deliveries_on_four_free_lanes():
    """AC1/AC3: four free lanes and four eligible issues give four starts at once."""
    board = [
        issue(str(n), labels=("prio:1",), body=f"## Expected files\n- src/m{n}.py\n") for n in range(1, 5)
    ]
    starts, started = _cycle_on(board, max_concurrent=4)
    assert starts == 4
    assert started == ["1", "2", "3", "4"]


def test_one_cycle_leaves_an_overlapping_issue_for_a_later_cycle():
    """AC1: an issue whose files overlap one just started waits, the rest fill lanes."""
    board = [
        issue("1", labels=("prio:1",), body="## Expected files\n- src/shared.py\n"),
        issue("2", labels=("prio:2",), body="## Expected files\n- src/shared.py\n"),
        issue("3", labels=("prio:2",), body="## Expected files\n- src/other.py\n"),
    ]
    starts, started = _cycle_on(board, max_concurrent=4)
    assert starts == 2
    assert started == ["1", "3"]


def test_one_cycle_never_starts_more_than_the_free_lanes():
    """AC1: the filling stops at the lane limit, even with more issues ready."""
    board = [
        issue(str(n), labels=("prio:1",), body=f"## Expected files\n- src/m{n}.py\n") for n in range(1, 6)
    ]
    starts, _started = _cycle_on(board, max_concurrent=2)
    assert starts == 2


def test_fill_free_lanes_stops_when_no_issue_is_left():
    started: list[str] = []
    picks = iter(["b", None, "c"])
    count = fill_free_lanes(
        "a", free_lanes=4, has_free_lane=lambda: True, start=started.append, next_pick=lambda: next(picks)
    )
    assert count == 2
    assert started == ["a", "b"]


def test_fill_free_lanes_starts_no_more_than_the_lanes_free_at_the_start():
    started: list[str] = []
    count = fill_free_lanes(
        "a", free_lanes=2, has_free_lane=lambda: True, start=started.append, next_pick=lambda: "b"
    )
    assert count == 2
    assert started == ["a", "b"]


def test_the_split_proposal_runs_at_most_once_every_thirty_minutes():
    """AC2: the cycles within 30 minutes of a proposal skip it; the next one runs it."""
    now = [0.0]
    calls: list[float] = []

    def propose() -> str:
        calls.append(now[0])
        return ""

    def sleep(seconds: float) -> None:
        now[0] += seconds

    loop = BoardLoop(fetch=list, deliver=lambda _issue: None, propose_splits=propose, clock=lambda: now[0])
    # Cycles ten minutes apart: at 0, 10, 20, 30 and 40 minutes.
    loop.run(max_cycles=5, sleep=sleep, interval_s=SPLIT_PROPOSAL_INTERVAL_S / 3)
    assert calls == [0.0, SPLIT_PROPOSAL_INTERVAL_S]


def test_the_split_cadence_is_due_first_and_then_after_the_interval():
    now = [100.0]
    cadence = SplitCadence(lambda: now[0], interval_s=10)
    assert cadence.due()
    now[0] = 109.0
    assert not cadence.due()
    now[0] = 110.0
    assert cadence.due()


def test_a_free_lane_is_filled_before_the_slow_upkeep_runs():
    """t-GH-2467: the round picks first; merge, split and escalation follow in the same round."""
    now = [0.0]
    order: list[str] = []
    events: list[tuple[str, dict[str, object]]] = []

    def slow(name: str):
        def step() -> str:
            order.append(name)
            now[0] += 120.0  # each upkeep step takes two minutes
            return ""

        return step

    def deliver(chosen) -> None:
        order.append(f"deliver {chosen.external_id}")

    def on_event(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))
        if kind == "loop.picked":
            order.append("picked")

    board = [issue("1", labels=("prio:1",), body="## Expected files\n- src/m1.py\n")]
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=deliver,
        on_event=on_event,
        merge_pass=slow("merge"),
        propose_splits=slow("split"),
        escalate=slow("escalate"),
        clock=lambda: now[0],
    )
    assert loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0) == 1
    upkeep = [step for step in order if step in {"merge", "split", "escalate"}]
    # Each slow step leaves the last merge pass three minutes old, so one follows it (issue #3977).
    assert upkeep == ["merge", "split", "merge", "escalate", "merge"]
    assert order.index("picked") < order.index("merge")
    first = [payload for kind, payload in events if kind == "loop.first_pick"]
    assert first == [{"seconds": 0.0, "started": 1}]


def test_a_round_that_picks_nothing_writes_no_first_pick_but_still_runs_upkeep():
    merged: list[str] = []
    events: list[str] = []
    loop = BoardLoop(
        fetch=list,
        deliver=lambda _issue: None,
        on_event=lambda kind, _payload: events.append(kind),
        merge_pass=lambda: merged.append("merge"),
    )
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    assert merged == ["merge"]
    assert "loop.first_pick" not in events


def test_overlap_search_skips_issues_without_a_number():
    no_number = issue("draft-1", body="- src/held.py\n")
    no_files = issue("12", body="## Why\n\nNeeded.\n")
    overlapping = issue("13", body="- src/held.py\n")
    running = [frozenset(), frozenset({"src/held.py"})]
    assert overlapping_issues([no_number, no_files, overlapping], running) == [13]


def _fresh_cycle(board, tmp_path, *, max_concurrent: int, ended=None, places=None) -> list[str]:
    """One cycle of a fresh loop beside the hand-off at ``tmp_path``; the lanes it picked on."""
    release = threading.Event()
    lanes: list[str] = []

    def on_event(kind: str, payload: dict[str, object]) -> None:
        if kind == "loop.picked":
            lanes.append(str(payload["lane"]))

    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=lambda _chosen: release.wait(timeout=5),
        on_event=on_event,
        max_concurrent=max_concurrent,
        places=places,
        held_issues=lambda: restart_handoff.held(root=tmp_path, ended=ended),
        held_lanes=lambda: restart_handoff.held_lanes(root=tmp_path, ended=ended),
        # The merge pass runs right after the round's picks, so every lane stays busy until
        # the round has picked; a timer let a slow round reuse a freed lane.
        merge_pass=release.set,
    )
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    return lanes


def _board(count: int, *, first: int = 10):
    return [
        issue(str(n), labels=("prio:1",), body=f"## Expected files\n- src/m{n}.py\n")
        for n in range(first, first + count)
    ]


def _drain(tmp_path, issues: list[str], *, pid: int | None = None) -> None:
    own = pid if pid is not None else os.getpid()
    restart_handoff.announce(issues, root=tmp_path, pid=own, lanes=["a", "b", "c"][: len(issues)])


def test_the_draining_loops_memory_is_added_back_so_one_lane_stays_free(tmp_path):
    """Issue #2550 AC1: 12.5 GiB free, three draining deliveries, cap four: one lane is picked."""
    _drain(tmp_path, ["1", "2", "3"])
    machine = capacity.Machine(cores=12, free_memory=int(12.5 * 1024**3), free_disk={})
    draining = capacity.with_draining(lambda: 0, lambda: restart_handoff.held(root=tmp_path))

    def places():
        return capacity.count_places(machine, in_flight=draining())

    assert places().count == 6
    assert len(_fresh_cycle(_board(5), tmp_path, max_concurrent=4, places=places)) == 1


def test_the_start_line_names_the_lanes_the_draining_loop_holds(tmp_path):
    """Issue #2550 AC2: the start line names the lane count and the draining loop's share."""
    _drain(tmp_path, ["1", "2", "3"])
    held = restart_handoff.held(root=tmp_path)
    machine = capacity.Machine(cores=12, free_memory=int(12.5 * 1024**3), free_disk={})
    places = capacity.count_places(machine, in_flight=len(held))
    line = lanes_line(places, 4, held=len(held))
    assert line == "4 lane(s), set by running_at_once; 3 held by the draining loop"
    assert lanes_line(places, 4) == "4 lane(s), set by running_at_once"


def test_a_draining_loop_holding_three_leaves_one_lane_of_four(tmp_path):
    """Issue #2495 AC1: cap four, three held by a draining loop, so the fresh loop picks one."""
    _drain(tmp_path, ["1", "2", "3"])
    assert len(_fresh_cycle(_board(5), tmp_path, max_concurrent=4)) == 1


def test_a_draining_loop_holding_three_leaves_three_lanes_of_six(tmp_path):
    """Issue #2495 AC1: the cap is the configured one, so a cap of six leaves three."""
    _drain(tmp_path, ["1", "2", "3"])
    assert len(_fresh_cycle(_board(5), tmp_path, max_concurrent=6)) == 3


def test_a_dead_draining_loop_frees_its_lanes(tmp_path):
    """Issue #2495 AC2: the lanes of a draining loop that died are free in the next round."""
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    _drain(tmp_path, ["1", "2", "3"], pid=gone.pid)
    assert _fresh_cycle(_board(5), tmp_path, max_concurrent=4) == ["a", "b", "c", "d"]


def test_a_delivery_the_draining_loop_finishes_frees_its_lane(tmp_path):
    """Issue #2495 AC2: the draining loop re-names what it holds as each delivery ends."""
    gates = {n: threading.Event() for n in ("1", "2")}
    started: list[str] = []

    def deliver(chosen):
        started.append(chosen.external_id)
        gates[chosen.external_id].wait(timeout=5)

    draining = BoardLoop(
        fetch=lambda: _board(2, first=1),
        deliver=deliver,
        max_concurrent=2,
        stop_requested=lambda: "dev-org restart" if len(started) == 2 else None,
        on_draining=lambda issues, lanes: restart_handoff.announce(
            [i.external_id for i in issues], root=tmp_path, lanes=lanes
        ),
    )
    drain = threading.Thread(
        target=lambda: draining.run(max_cycles=None, interval_s=0.01, sleep=lambda _s: time.sleep(0.01)),
        daemon=True,
    )
    drain.start()
    deadline = time.monotonic() + 5
    while set(restart_handoff.held(root=tmp_path)) != {"1", "2"} and time.monotonic() < deadline:
        time.sleep(0.01)
    gates["1"].set()
    while set(restart_handoff.held(root=tmp_path)) != {"2"} and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(restart_handoff.held_lanes(root=tmp_path)) == 1
    assert len(_fresh_cycle(_board(5), tmp_path, max_concurrent=4)) == 3
    gates["2"].set()
    drain.join(timeout=5)
    assert restart_handoff.held(root=tmp_path) == {}


def test_the_fresh_loop_takes_the_letters_the_draining_loop_does_not_hold(tmp_path):
    """Issue #2495 AC3: a draining loop on a, b and c leaves the fresh loop's delivery on d."""
    _drain(tmp_path, ["1", "2", "3"])
    assert _fresh_cycle(_board(5), tmp_path, max_concurrent=4) == ["d"]


def _engine_cycle(board, *, engine_lanes, max_concurrent):
    """Run one cycle with per-engine lanes; return the started ids per engine."""
    release = threading.Event()
    started: list[str] = []
    lock = threading.Lock()

    def deliver(chosen):
        with lock:
            started.append(chosen.external_id)
        release.wait(timeout=5)

    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=deliver,
        on_event=lambda _k, _p: None,
        max_concurrent=max_concurrent,
        engine_lanes=engine_lanes,
    )
    try:
        loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    finally:
        release.set()
    by_id = {item.external_id: item for item in board}
    by_engine: dict[str, list[str]] = {}
    for name in sorted(started):
        by_engine.setdefault(engine_lanes.engine_for(by_id[name]), []).append(name)
    return by_engine


def _labelled_board(count: int, label: str, first: int) -> list:
    return [
        issue(str(n), labels=("prio:1", label), body=f"## Expected files\n- src/m{n}.py\n")
        for n in range(first, first + count)
    ]


def test_each_engine_fills_only_its_own_lanes():
    """Issue #2498 AC1: four Claude Code and two DeepSeek lanes start six at most, four and two."""
    board = _labelled_board(6, "engine:claude-code", 1) + _labelled_board(5, "engine:deepseek", 20)
    lanes = EngineLanes(
        counts={"claude-code": 4, "deepseek": 2},
        engine_for=lambda i: "claude-code" if "engine:claude-code" in i.labels else "deepseek",
    )
    by_engine = _engine_cycle(board, engine_lanes=lanes, max_concurrent=lanes.total())
    assert len(by_engine["claude-code"]) == 4
    assert len(by_engine["deepseek"]) == 2


def test_an_issue_for_a_full_engine_waits_for_its_lane():
    """Issue #2498 AC1: with the DeepSeek lanes full, a third DeepSeek issue starts nothing."""
    board = _labelled_board(3, "engine:deepseek", 1)
    lanes = EngineLanes(counts={"claude-code": 4, "deepseek": 2}, engine_for=lambda _i: "deepseek")
    by_engine = _engine_cycle(board, engine_lanes=lanes, max_concurrent=lanes.total())
    assert by_engine == {"deepseek": ["1", "2"]}


def test_unfinished_deepseek_issue_takes_a_claude_code_lane():
    """Issue #2498 AC2: an issue DeepSeek left unfinished is handed to a Claude Code lane."""
    ledger = {"1": [{"engine": "deepseek", "outcome": "partial"}], "2": [], "3": []}

    def engine_for(chosen) -> str:
        return engine_choice.choose_engine(
            labels=chosen.labels,
            configured="deepseek",
            attempts=ledger[chosen.external_id],
            claude_today=0,
            claude_cap=10,
        ).engine

    board = _labelled_board(3, "ready", 1)
    lanes = EngineLanes(counts={"claude-code": 1, "deepseek": 1}, engine_for=engine_for)
    by_engine = _engine_cycle(board, engine_lanes=lanes, max_concurrent=lanes.total())
    assert by_engine == {"claude-code": ["1"], "deepseek": ["2"]}


def test_without_engine_counts_the_loop_runs_running_at_once_lanes():
    """Issue #2498 AC3: no per-engine counts keeps ``running_at_once`` lanes, whatever the labels."""
    board = _labelled_board(3, "engine:claude-code", 1) + _labelled_board(3, "engine:deepseek", 10)
    starts, started = _cycle_on(board, max_concurrent=2)
    assert starts == 2
    assert started == ["1", "2"]


def test_a_draining_loop_that_finishes_one_of_three_lists_two(tmp_path):
    """Issue #2523 AC1: the drain hook rewrites the entry as soon as one delivery ends."""
    gates = {n: threading.Event() for n in ("1", "2", "3")}
    started: list[str] = []

    def deliver(chosen):
        started.append(chosen.external_id)
        gates[chosen.external_id].wait(timeout=5)

    draining = BoardLoop(
        fetch=lambda: _board(3, first=1),
        deliver=deliver,
        max_concurrent=3,
        stop_requested=lambda: "dev-org restart" if len(started) == 3 else None,
        on_draining=loop_drain.DrainHandOff(
            lambda _k, _p: None,
            lambda: None,
            lambda issues, lanes: restart_handoff.announce(issues, root=tmp_path, lanes=lanes),
        ),
    )
    drain = threading.Thread(
        target=lambda: draining.run(max_cycles=None, interval_s=0.01, sleep=lambda _s: time.sleep(0.01)),
        daemon=True,
    )
    drain.start()
    deadline = time.monotonic() + 5
    while len(restart_handoff.held(root=tmp_path)) != 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    gates["2"].set()
    while len(restart_handoff.held(root=tmp_path)) != 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert set(restart_handoff.held(root=tmp_path)) == {"1", "3"}
    assert len(restart_handoff.held_lanes(root=tmp_path)) == 2
    for gate in gates.values():
        gate.set()
    drain.join(timeout=5)


def _trace_ended(trace, external_id: str) -> None:
    record = {
        "event_type": "loop.delivered",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"external_id": external_id, "lane": "a"},
    }
    with trace.open("a", encoding="utf-8") as handle:
        handle.write("not json\n" + json.dumps(record) + "\n")


def test_a_stale_entry_holds_no_lane_for_a_delivery_the_trace_shows_ended(tmp_path):
    """Issue #2523 AC2: an entry never rewritten after #1 ended leaves its lane to the fresh loop."""
    _drain(tmp_path, ["1", "2", "3"])
    trace = tmp_path / "follow.jsonl"
    _trace_ended(trace, "1")

    def ended() -> dict[str, str]:
        return loop_drain.ended_on_trace(trace)

    assert set(restart_handoff.held(root=tmp_path, ended=ended)) == {"2", "3"}
    assert restart_handoff.held_lanes(root=tmp_path, ended=ended) == {"b", "c"}
    assert set(restart_handoff.held(root=tmp_path)) == {"1", "2", "3"}
    assert _fresh_cycle(_board(5), tmp_path, max_concurrent=4, ended=ended) == ["a", "d"]


def _settings_lanes(tmp_path, monkeypatch):
    """The engine lanes ``from_settings`` builds from a settings file with a ``[lanes]`` table."""
    config = tmp_path / "config.toml"
    config.write_text("[lanes]\nclaude-code = 4\nopencode = 2\n\n[opencode]\nusd_per_day = 2.0\n")
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", config)
    wired = engine_lanes_wiring.from_settings(lambda _k, _p: None, tmp_path / "follow.jsonl", delivery_wiring)
    return wired.lanes, wired.assignments


def test_settings_lanes_run_four_claude_code_and_two_opencode(tmp_path, monkeypatch):
    """Issue #2545 AC1: four Claude Code and two OpenCode lanes from the settings, Claude Code first."""
    lanes, assignments = _settings_lanes(tmp_path, monkeypatch)
    assert lanes is not None
    assert lanes.total() == 6
    board = _labelled_board(9, "ready", 1)
    _engine_cycle(board, engine_lanes=lanes, max_concurrent=lanes.total())
    engines = sorted(assignments.engines.values())
    assert engines == ["claude-code"] * 4 + ["opencode"] * 2
    first = [assignments.engines[str(n)] for n in range(1, 5)]
    assert first == ["claude-code"] * 4


def test_a_claude_code_issue_waits_for_a_claude_code_lane(tmp_path, monkeypatch):
    """Issue #2545 AC1: issues labelled engine:claude-code never take an OpenCode lane."""
    lanes, assignments = _settings_lanes(tmp_path, monkeypatch)
    board = _labelled_board(6, "engine:claude-code", 1)
    _engine_cycle(board, engine_lanes=lanes, max_concurrent=lanes.total())
    assert sorted(assignments.engines.values()) == ["claude-code"] * 4


def _lane_runs(lane: str) -> bool:
    return any(thread.name == f"dev-org-lane-{lane}" for thread in threading.enumerate())


def _wait_until_lane_ends(lane: str) -> None:
    """Wait for the lane's thread to end, and fail after ten seconds instead of waiting for good."""
    deadline = time.monotonic() + 10
    while _lane_runs(lane):
        assert time.monotonic() < deadline, (
            f"thread dev-org-lane-{lane} still runs; did an earlier test leave it?"
        )
        time.sleep(0.001)


UPKEEP_STEPS = ("blockage_check", "merge_pass", "propose_splits", "escalate")


def _slow_upkeep_loop(events: list[tuple[str, dict[str, object]]], step: str, ended: list[bool]) -> BoardLoop:
    """A one-lane loop whose first delivery ends while the slow upkeep ``step`` runs (issue #2542).

    ``ended`` says whether the second delivery had started when the step gave up waiting.
    """
    board = [issue("1", body="- a.py\n"), issue("2", body="- b.py\n")]
    delivered: list[str] = []
    upkeep_runs, second_started = threading.Event(), threading.Event()

    def deliver(chosen):
        delivered.append(chosen.external_id)
        if chosen.external_id == "2":
            second_started.set()
        else:
            upkeep_runs.wait(timeout=5)

    def slow_step() -> bool:
        upkeep_runs.set()
        ended.append(second_started.wait(timeout=5))
        return False

    loop = BoardLoop(
        fetch=lambda: [i for i in board if i.external_id not in delivered],
        deliver=deliver,
        on_event=lambda kind, payload: events.append((kind, payload)),
        max_concurrent=1,
    )
    setattr(loop, step, slow_step)
    loop.upkeep_poll_s = 0.01
    return loop


@pytest.mark.parametrize("step", UPKEEP_STEPS)
def test_a_lane_freed_during_slow_upkeep_is_filled_before_the_upkeep_ends(step: str) -> None:
    """Issue #2542 AC1: whichever upkeep step is slow, the freed lane is filled while it runs."""
    events: list[tuple[str, dict[str, object]]] = []
    ended: list[bool] = []
    starts = _slow_upkeep_loop(events, step, ended).run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    assert [p["external_id"] for kind, p in events if kind == "loop.picked"] == ["1", "2"]
    assert ended == [True]
    assert starts == 2


def test_an_issue_filed_during_slow_upkeep_is_started_within_a_minute() -> None:
    """Issue #2542 AC1: with a lane free all along, a new ready issue starts before the upkeep ends."""
    now = [0.0]
    board: list = []
    started = threading.Event()
    ended: list[bool] = []

    def merge_pass() -> None:
        board.append(issue("1", body="- a.py\n"))
        now[0] += 56.0
        ended.append(started.wait(timeout=5))

    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=lambda _chosen: started.set(),
        merge_pass=merge_pass,
        clock=lambda: now[0],
    )
    loop.upkeep_poll_s = 0.01
    assert loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0) == 1
    assert ended == [True]


def test_a_failed_look_during_upkeep_does_not_stop_the_next_one() -> None:
    """Issue #2542 AC1: one unreadable board during the upkeep is written down, then looked at again."""
    now = [0.0]
    looks: list[int] = []
    events: list[str] = []
    looked_again = threading.Event()

    def fetch() -> list:
        looks.append(1)
        now[0] += 60.0
        if len(looks) == 2:
            raise RuntimeError
        if len(looks) == 3:
            looked_again.set()
        return []

    loop = BoardLoop(
        fetch=fetch,
        deliver=lambda _chosen: None,
        on_event=lambda kind, _payload: events.append(kind),
        merge_pass=lambda: looked_again.wait(timeout=5),
        clock=lambda: now[0],
    )
    loop.upkeep_poll_s = 0.01
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    assert looked_again.is_set()
    assert "loop.cycle_failed" in events


def test_slow_pull_request_reads_never_hold_up_a_start() -> None:
    """Issue #2542 AC1: open pull requests are read beside the looks, and a send-back is picked next."""
    board = [issue("1", body="- a.py\n", has_open_pr=True), issue("2", body="- b.py\n")]
    delivered: list[str] = []
    in_time: list[bool] = []
    ready_started = threading.Event()

    def deliver(chosen) -> None:
        delivered.append(chosen.external_id)
        if chosen.external_id == "2":
            ready_started.set()

    def slow_read(asked) -> SentBack | None:
        if asked.external_id != "1":
            return None
        in_time.append(ready_started.wait(timeout=5))
        return SentBack("9", Review("CHANGES_REQUESTED", "2026-12-21T12:00:00Z", "Fix it."))

    loop = BoardLoop(fetch=lambda: list(board), deliver=deliver)
    loop.review_retry = ReviewRetry(source=slow_read)
    loop.run(max_cycles=2, sleep=lambda _s: None, interval_s=0)
    assert in_time[0]
    assert delivered == ["2", "1"]


def test_a_lane_freed_during_the_pause_ends_the_pause() -> None:
    """Issue #2542 AC1: the pause between rounds ends at the first step after a lane frees."""
    release = threading.Event()
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        if len(slept) == 2:
            release.set()
            _wait_until_lane_ends("a")

    loop = BoardLoop(
        fetch=lambda: [issue("1", body="- a.py\n")],
        deliver=lambda _chosen: release.wait(timeout=5),
        tmux_tick=lambda: None,
        max_concurrent=1,
    )
    loop.run(max_cycles=2, sleep=sleep, interval_s=60, tick_interval_s=5)
    assert slept == [5, 5]


def test_the_pause_never_lets_a_look_grow_older_than_a_minute() -> None:
    """Issue #2542 AC1: after 12 s of upkeep the pause ends before the last look is 60 s old."""
    now = [0.0]
    looks: list[float] = []

    def fetch() -> list:
        looks.append(now[0])
        return []

    def pass_time(seconds: float) -> None:
        now[0] += seconds

    loop = BoardLoop(
        fetch=fetch,
        deliver=lambda _chosen: None,
        merge_pass=lambda: pass_time(12.0),
        tmux_tick=lambda: None,
        clock=lambda: now[0],
    )
    loop.run(max_cycles=2, sleep=pass_time, interval_s=60, tick_interval_s=5)
    assert looks == [0.0, 57.0]


def test_the_trace_records_how_long_a_lane_stood_free_before_it_was_filled() -> None:
    """Issue #2542 AC2: ``lane.filled`` names the lane and the seconds that same lane stood free."""
    now = [0.0]
    gates = {"1": threading.Event(), "2": threading.Event()}
    events: list[tuple[str, dict[str, object]]] = []
    board = [issue(str(n), body=f"- m{n}.py\n") for n in range(1, 3)]

    def free(external_id: str, lane: str, at: float) -> None:
        now[0] = at
        gates[external_id].set()
        _wait_until_lane_ends(lane)

    def between_rounds(_seconds: float) -> None:
        free("2", "b", 10.0)
        free("1", "a", 30.0)
        now[0] = 40.0
        board[:] = [issue("3", body="- m3.py\n"), issue("4", body="- m4.py\n")]

    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=lambda chosen: (
            gates[chosen.external_id].wait(timeout=5) if chosen.external_id in gates else None
        ),
        on_event=lambda kind, payload: events.append((kind, payload)),
        max_concurrent=2,
        clock=lambda: now[0],
    )
    loop.run(max_cycles=2, sleep=between_rounds, interval_s=1)
    filled = [p for kind, p in events if kind == "lane.filled"]
    assert filled[0] == {"lane": "a", "free_s": 10.0}


def _counted_lanes(calls: list[str], answers: dict[str, list[bool]] | None = None) -> EngineLanes:
    """Lanes of any engine whose gate notes each call; ``answers`` scripts a gate's replies."""

    def may_start(engine: str) -> bool:
        calls.append(engine)
        replies = (answers or {}).get(engine)
        return replies.pop(0) if replies else True

    return EngineLanes(counts={"claude-code": 4, "deepseek": 2}, engine_for=_by_label, may_start=may_start)


def _by_label(chosen) -> str | None:
    """The engine an issue's label names, or None when any engine may take it."""
    names = [label.removeprefix("engine:") for label in chosen.labels if label.startswith("engine:")]
    return names[0] if names else None


def test_a_look_asks_each_engine_once_and_picks_the_same():
    """Issue #4053 AC1 and AC3: thirty candidates ask each gate once a look, and pick as before."""
    board = _labelled_board(15, "engine:claude-code", 1) + _labelled_board(15, "engine:deepseek", 20)
    calls: list[str] = []
    by_engine = _engine_cycle(board, engine_lanes=_counted_lanes(calls), max_concurrent=6)
    open_lanes = EngineLanes(counts={"claude-code": 4, "deepseek": 2}, engine_for=_by_label)
    assert by_engine == _engine_cycle(board, engine_lanes=open_lanes, max_concurrent=6)
    assert by_engine == {"claude-code": ["1", "2", "3", "4"], "deepseek": ["20", "21"]}
    # The look asks each engine once; each of the six starts asks its own engine afresh.
    assert calls.count("claude-code") == 1 + 4
    assert calls.count("deepseek") == 1 + 2


def test_the_next_look_asks_each_engine_again():
    """Issue #4053 AC1: a gate's answer is kept for one look only."""
    calls: list[str] = []
    board = _labelled_board(30, "ready", 1)
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=lambda _c: None,
        on_event=lambda _k, _p: None,
        engine_lanes=_counted_lanes(calls),
    )
    loop.run_once()
    loop.run_once()
    # Any engine may take these issues, so each look stops at the first open one.
    assert calls == ["claude-code", "claude-code"]


def test_a_lane_that_closes_during_the_look_is_not_taken():
    """Issue #4053 AC2: the start asks the gate afresh, and a gate closed since the look starts nothing."""
    calls: list[str] = []
    # The look's question and the first start find it open; the second start finds it closed.
    lanes = _counted_lanes(calls, {"deepseek": [True, True, False]})
    lanes = EngineLanes(counts={"deepseek": 2}, engine_for=lambda _i: "deepseek", may_start=lanes.may_start)
    by_engine = _engine_cycle(_labelled_board(30, "ready", 1), engine_lanes=lanes, max_concurrent=2)
    assert by_engine == {"deepseek": ["1"]}
    assert calls == ["deepseek", "deepseek", "deepseek"]
