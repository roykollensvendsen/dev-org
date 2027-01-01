"""Loop restart without an idle lane (t-GH-878).

A graceful restart must not park an idle lane behind one long delivery. When
the loop-wide stop marker (the ``dev-org interrupt``/``stop`` a code-advance
restart writes) asks a ``work --loop`` to stop so it can restart on new code,
the loop drains only the deliveries that are *still writing code* and adopts
the rest — a delivery that has its local checks or its push left is left to
finish under the new loop, which picks it up through its durable lease and
open branch/PR rather than starting it again. The wait is bounded so no lane
waits longer than :data:`RESTART_WAIT_S` (ten minutes), and the trace names
the deliveries it waits for and since when.

These tests prove the loop's restart-drain behaviour with stand-in deliveries
and a fake clock: a ``writing_code`` probe says whether an in-flight lane is
still writing, a fake ``clock`` advances the ten-minute bound without real
waiting, and a blocking ``deliver`` keeps a stand-in lane in flight so the
adoption is observable.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any

from dev_org.core.board.loop.board_loop import RESTART_WAIT_S, BoardLoop
from dev_org.entries.commands.work.loop_stop_reason import StopReasons
from dev_org.foundation.state.trace_file import append_record
from dev_org.model.board.board import BoardIssue
from dev_org.service.journal.sinks import loop_journal

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def issue(number: str, **kwargs: object) -> BoardIssue:
    """A slice-shaped board issue; the expected file makes lanes non-overlapping.

    Mirrors the board double's helper: a BOARD-R4 body with a Why, acceptance
    criteria, expected files and a Depends-on section, so the selection treats
    it as a clear eligible slice.
    """
    labels = set(kwargs.get("labels", ()))  # type: ignore[arg-type]
    labels.add("ready")
    if not any(label.startswith("type:") for label in labels):
        labels.add("type:delivery")
    if not any(label.startswith("prio:") for label in labels):
        labels.add("prio:2")
    body = str(kwargs.get("body", ""))
    depends = kwargs.get("depends", ())
    if "## Why" not in body:
        files = [line[2:] for line in body.splitlines() if line.startswith("- ")] or ["src/x.py"]
        depends_lines = "\n".join(f"- #{n}" for n in depends) or "- nothing"  # type: ignore[union-attr]
        body = (
            "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
            "## Expected files\n\n"
            + "\n".join(f"- {path}" for path in files)
            + f"\n\n## Depends on\n\n{depends_lines}\n"
        )
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset(labels),
        body=body,
        dependencies={},
    )


class Recorded:
    """An event sink that records every loop event, and a blocking deliver."""

    def __init__(self) -> None:
        """Start with no events and no release latches."""
        self.events: list[tuple[str, dict[str, object]]] = []
        self.started: list[str] = []
        self.releases: dict[str, threading.Event] = {}
        #: Set once every lane the test cares about has been seen in flight, so
        #: the loop-wide stop marker can be armed without a race.
        self.all_in_flight = threading.Event()

    def on_event(self, event_type: str, payload: dict[str, object]) -> None:
        """Record one loop event."""
        self.events.append((event_type, payload))

    def deliver(self, chosen: BoardIssue) -> str:
        """A blocking stand-in delivery that records its start."""
        self.started.append(chosen.external_id)
        self.releases.setdefault(chosen.external_id, threading.Event())
        self.releases[chosen.external_id].wait(timeout=20)
        return f"PR-{chosen.external_id}"


class FakeClock:
    """An injectable monotonic clock that advances a set step on each read.

    The restart-drain reads the clock to test its ten-minute bound. Advancing
    ``RESTART_WAIT_S`` on each read makes a stand-in lane that never stops
    writing cross the bound as soon as the drain next probes it, so the test
    proves the cap without any real ten-minute wait.
    """

    def __init__(self, step: float = RESTART_WAIT_S) -> None:
        """A clock starting at zero that jumps ``step`` on every read."""
        self.value = 0.0
        self.step = step

    def __call__(self) -> float:
        """Read the clock and advance it by the step."""
        self.value += self.step
        return self.value - self.step


def _arming_marker() -> tuple[Callable[[], str | None], threading.Event]:
    """A ``stop_requested`` that returns its author once a gate is set.

    The loop-wide stop marker is the restart surface (dev-org interrupt / stop):
    it returns ``"dev-org interrupt"`` only after a test arms the gate, so
    deliveries are in flight before the restart is requested.
    """
    gate = threading.Event()

    def stop_requested() -> str | None:
        return "dev-org interrupt" if gate.is_set() else None

    return stop_requested, gate


def test_a_restart_waits_only_for_the_still_writing_lane_and_names_it() -> None:
    """AC1/AC2: the drain waits only for still-writing code, and the trace says so.

    Two lanes are in flight when a restart is requested. One is still writing
    code (its ``writing_code`` probe stays True); the other has only its local
    checks or push left (past writing). The drain adopts the past-writing lane
    without waiting for it, waits only for the still-writing one, and names
    that delivery and since when on ``loop.restart_wait`` events.
    """
    recorded = Recorded()
    board = [issue("1", body="- src/one.py\n"), issue("2", body="- src/two.py\n")]
    stop_requested, gate = _arming_marker()
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        stop_requested=stop_requested,
        # Issue 2 is still writing; issue 1 has passed its writing phase, so
        # the restart adopts it instead of waiting for it to finish.
        writing_code=lambda chosen: chosen.external_id == "2",
        clock=FakeClock(),
    )

    done = threading.Event()
    deliveries = {"n": 0}

    def run_it() -> None:
        deliveries["n"] = loop.run(max_cycles=None, sleep=lambda _seconds: None, interval_s=0)
        done.set()

    thread = threading.Thread(target=run_it, daemon=True)
    thread.start()
    # Both lanes start and then block; only then is the restart requested.
    assert _wait_until(lambda: set(recorded.started) == {"1", "2"})
    gate.set()

    assert done.wait(timeout=10), "the restart must not park on a run-on delivery"

    waiting: list[dict[str, object]] = [
        payload for kind, payload in recorded.events if kind == "loop.restart_wait"
    ]
    assert waiting, "a restart wait must be visible on the trace"
    # It names only the still-writing delivery (issue 2), never the adopted one.
    assert set(waiting[0]["waiting"]) == {2}  # type: ignore[arg-type]
    # It names since when the wait stands.
    assert _is_iso(waiting[0]["since"])
    assert isinstance(waiting[0]["waited_for_s"], int)

    for release in recorded.releases.values():
        release.set()
    thread.join(timeout=10)
    assert deliveries["n"] == 2


def test_a_lane_past_writing_is_adopted_then_the_restart_proceeds() -> None:
    """AC2: a lane that stops writing is abandoned, so the restart need not wait.

    A still-writing lane finishes its writing phase mid-drain; the moment its
    ``writing_code`` probe turns False it is adopted, the wait set empties, and
    the restart proceeds even though the delivery's thread has not ended.
    """
    recorded = Recorded()
    board = [issue("1", body="- src/pickle.py\n"), issue("2", body="- src/other.py\n")]
    stop_requested, gate = _arming_marker()
    # Both start writing; issue 1 stops writing the moment the drain asks.
    stopped_writing: list[str] = []
    state = {"1": True, "2": True}
    writing_calls = 0

    def writing_code(chosen: BoardIssue) -> bool:
        nonlocal writing_calls
        writing_calls += 1
        if state[chosen.external_id]:
            state[chosen.external_id] = False
            stopped_writing.append(chosen.external_id)
        return state[chosen.external_id]

    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        stop_requested=stop_requested,
        writing_code=writing_code,
        clock=FakeClock(),
    )

    done = threading.Event()

    def run_it() -> None:
        loop.run(max_cycles=None, sleep=lambda _seconds: None, interval_s=0)
        done.set()

    thread = threading.Thread(target=run_it, daemon=True)
    thread.start()
    assert _wait_until(lambda: set(recorded.started) == {"1", "2"})
    gate.set()

    assert done.wait(timeout=10), "the restart must proceed once nothing still writes"
    # Both lanes gave up writing; the wait set emptied, so the drain ended.
    assert set(stopped_writing) == {"1", "2"}

    for release in recorded.releases.values():
        release.set()
    thread.join(timeout=10)


def test_no_lane_waits_longer_than_the_restart_bound() -> None:
    """AC3: a still-writing lane is adopted once the ten-minute bound is reached.

    A stand-in delivery keeps writing forever past a restart; the drain adopts
    it as soon as the bound is reached, so ``run()`` returns and the running
    delivery is left to the new loop rather than holding the restart open.
    """
    recorded = Recorded()
    board = [issue("1", body="- src/long.py\n"), issue("2", body="- src/other.py\n")]
    stop_requested, gate = _arming_marker()
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        stop_requested=stop_requested,
        # Issue 1 never stops writing; issue 2 is past writing.
        writing_code=lambda chosen: chosen.external_id == "1",
        clock=FakeClock(),
    )

    done = threading.Event()
    deliveries = {"n": 0}

    def run_it() -> None:
        deliveries["n"] = loop.run(max_cycles=None, sleep=lambda _seconds: None, interval_s=0)
        done.set()

    thread = threading.Thread(target=run_it, daemon=True)
    thread.start()
    assert _wait_until(lambda: set(recorded.started) == {"1", "2"})
    gate.set()

    assert done.wait(timeout=10), "the bound must release a never-stop-writing lane"

    # The delivery that is still writing was adopted: at the bound the loop
    # returned without waiting for it to finish (its lane thread is still alive).
    # The past-writing lane was adopted immediately and is likewise released.
    for release in recorded.releases.values():
        release.set()
    thread.join(timeout=10)
    assert deliveries["n"] == 2


def test_a_same_process_stop_still_waits_for_every_lane() -> None:
    """The old guarantee holds for a same-process stop, not a restart.

    A ``request_stop()`` (a SIGINT in the foreground) is not a restart, so the
    loop still drains every in-flight lane to completion before returning,
    exactly as issue #225 promised. Only the loop-wide marker adopts lanes
    (t-GH-878).
    """
    recorded = Recorded()
    board = [issue("1", body="- src/keep.py\n")]
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        # A legacy marker that never names an author is not a restart either;
        # only a named marker drains by adoption. ``None`` keeps the full drain.
        writing_code=lambda _issue: True,
    )

    done = threading.Event()

    def run_it() -> None:
        loop.run(max_cycles=None, sleep=lambda _seconds: None, interval_s=0)
        done.set()

    thread = threading.Thread(target=run_it, daemon=True)
    thread.start()
    assert _wait_until(lambda: "1" in recorded.started)
    loop.request_stop()

    # A same-process stop is not a restart: it never emits a ``loop.restart_wait``.
    assert not done.wait(timeout=0.2), "a same-process stop must keep waiting for the lane"
    recorded.releases["1"].set()
    assert done.wait(timeout=10), "the same-process stop waits for the lane to finish"

    thread.join(timeout=10)
    kinds = {kind for kind, _ in recorded.events}
    assert "loop.restart_wait" not in kinds


def _wait_until(condition: Callable[[], bool], timeout: float = 10) -> bool:
    """Poll ``condition`` until it holds, or return False on timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.005)
    return condition()


def _is_iso(value: object) -> bool:
    """Whether ``value`` reads back as an ISO 8601 moment."""
    if not isinstance(value, str):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


# -- a restart after a lost loop writes the stop the old loop never wrote (issue #5888)

#: A process id no live process has: far above any real pid limit.
_GONE_PID = 2_000_000_000


class _QuietLoop:
    """The part of the board loop a stop reason reads, for a loop asked nothing."""

    on_draining = None
    requested_stop = False

    def request_stop(self) -> None:
        """Nothing to stop in a stand-in."""


def _trace_writer(trace: Path) -> Callable[[str, dict[str, object]], None]:
    """An emitter that appends a loop event to ``trace`` the way the loop's sink does."""

    def emit(kind: str, payload: dict[str, object]) -> None:
        record: dict[str, object] = {
            "event_type": kind,
            "source": "dev-org-loop",
            "occurred_at": _now(),
            "payload": payload,
        }
        append_record(trace, record)

    return emit


def _now() -> str:
    """The current moment as the trace writes it."""
    return datetime.now(UTC).isoformat()


def _restart(trace: Path) -> list[tuple[str, dict[str, Any]]]:
    """Start and end one loop on ``trace``, wired as ``work --loop`` wires it; the events it adds."""
    before = len(_events(trace))
    emit = _trace_writer(trace)
    StopReasons(_QuietLoop(), emit, lost=partial(loop_journal.lost_loop_stop, trace)).run(lambda: 0)
    return _events(trace)[before:]


def _events(trace: Path) -> list[tuple[str, dict[str, Any]]]:
    """Every event on the trace, as kind and payload."""
    if not trace.exists():
        return []
    lines = trace.read_text(encoding="utf-8").splitlines()
    return [(record["event_type"], record["payload"]) for record in map(json.loads, lines)]


def _old_loop(trace: Path, *, stopped: bool) -> str:
    """Write an old loop's start and last event, and its stop when it was asked; the last time."""
    emit = _trace_writer(trace)
    emit("loop.started", {"started_by": "dev-org", "pid": _GONE_PID})
    last = {"event_type": "loop.idle", "source": "dev-org-loop", "occurred_at": "2026-12-30T08:00:00+00:00"}
    append_record(trace, {**last, "payload": {"reason": "nothing clear"}})
    if stopped:
        emit("loop.stopped", {"reason": "stop marker", "ran_s": 5, "runs_on": [], "pid": _GONE_PID})
    return str(last["occurred_at"])


def test_a_restart_after_a_lost_loop_writes_its_stop_first(tmp_path: Path) -> None:
    """AC1: one ``loop stopped``, cause lost, with the old loop's last event time, then the start."""
    trace = tmp_path / "follow.jsonl"
    last = _old_loop(trace, stopped=False)

    added = _restart(trace)

    assert [kind for kind, _ in added] == ["loop.stopped", "loop.started", "loop.stopped"]
    lost = added[0][1]
    assert lost["reason"] == "lost"
    assert lost["last_event_at"] == last
    assert lost["pid"] == _GONE_PID


def test_a_restart_after_an_asked_stop_writes_no_extra_stop(tmp_path: Path) -> None:
    """AC2: a stop someone asked for already closed the old loop; the restart adds only its own."""
    trace = tmp_path / "follow.jsonl"
    _old_loop(trace, stopped=True)

    added = _restart(trace)

    assert [kind for kind, _ in added] == ["loop.started", "loop.stopped"]


def test_two_restarts_after_one_lost_loop_write_its_stop_once(tmp_path: Path) -> None:
    """AC3: the lost loop's stop closes it, so the second restart adds no second one."""
    trace = tmp_path / "follow.jsonl"
    _old_loop(trace, stopped=False)

    _restart(trace)
    _restart(trace)

    reasons = [payload["reason"] for kind, payload in _events(trace) if kind == "loop.stopped"]
    assert reasons.count("lost") == 1


def test_a_draining_loop_that_still_runs_is_not_lost(tmp_path: Path) -> None:
    """A loop still alive beside the new one is draining: no lost stop is written for it."""
    trace = tmp_path / "follow.jsonl"
    _trace_writer(trace)("loop.started", {"started_by": "dev-org", "pid": os.getppid()})

    assert loop_journal.lost_loop_stop(trace) is None
