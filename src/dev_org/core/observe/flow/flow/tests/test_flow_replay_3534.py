"""Replay the issue #3534 stall from its board and trace, with the holds the work loop runs (issues #5966, #6548).

On 21 December the split proposal for issue #863 failed again and again (72
times by morning) while four issues waited for the groomer. The excerpt in
``fixtures/stall_3534.jsonl`` beside this file keeps the five issues as the board
showed them, one real pick pass of that night, and the first three failed
proposals. Each later pass repeats the kept one at the loop's 60-second pick
interval, and the failures fall between the passes at the times they were
written. After each pass the replay runs the timed hold, the split hold and
the lift, in the order ``dev-org work`` runs them, on a board double. The timed
hold acts first, so issue #863 is held for a set time by a trace record alone,
and no label is written. No engine is started: the groomer after the replay
is a double that fails only on issue #863 and reads its failure count and the
timed holds from the replay's trace, as the work loop's groom step does.
A second replay runs that night's idle lane at every look, so the test sees
it ask for issue #863 until the hold, and groom a waiting issue at the next look.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Self

from dev_org.core.observe.flow.flow.hold_and_move_on import HOLD_TIME, RULE, UNDO
from dev_org.core.observe.flow.flow.hold_failing_split import body_digest
from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.core.plan.groom.groom_door import FailedProposals
from dev_org.core.plan.groom.groom_step import GroomStep
from dev_org.model.backlog.backlog_groom import GroomNeed, serve_groom_needs
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring.flow_watch import split_lift_watch, timed_split_hold_watch
from dev_org.service.loop.loop_wiring.groom_split import TimedHolds, split_hold_watch

if TYPE_CHECKING:
    import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "stall_3534.jsonl"
BLOCKER = "863"
WAITING = ("2198", "3181", "3361", "3437")
LIMIT = timedelta(minutes=15)
INTERVAL = timedelta(seconds=60)
ERROR = "the engine's split proposal has no parts"
SLICE = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/dev_org/core/observe/flow/flow/top_blocker.py\n\n## Depends on\n\n- nothing\n"
)


def _lines() -> list[dict[str, object]]:
    text = FIXTURE.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _records(kind_prefix: str) -> list[dict[str, object]]:
    return [r for r in _lines() if str(r.get("event_type", "")).startswith(kind_prefix)]


def _at(record: dict[str, object]) -> datetime:
    return datetime.fromisoformat(str(record["occurred_at"]))


def _shifted(record: dict[str, object], by: timedelta) -> dict[str, object]:
    return record | {"occurred_at": (_at(record) + by).isoformat()}


def _timeline() -> list[dict[str, object]]:
    """The kept pass at every pick interval past the limit, with the failures between at their times."""
    kept, failed = _records("loop."), _records("backlog.groom_failed")
    repeats = int(LIMIT / INTERVAL) + 1
    passes = [_shifted(r, INTERVAL * n) for n in range(repeats + 1) for r in kept]
    return sorted(passes + failed, key=_at)


def _first_failure() -> datetime:
    return min(map(_at, _records("backlog.groom_failed")))


class Board:
    """A board double of the five issues from the excerpt; it remembers every change asked of it."""

    def __init__(self) -> None:
        kept = [r["board_issue"] for r in _lines() if "board_issue" in r]
        self.issues = {
            str(b["external_id"]): BoardIssue(  # type: ignore[index]
                external_id=str(b["external_id"]),  # type: ignore[index]
                title=str(b["title"]),  # type: ignore[index]
                labels=frozenset(b["labels"]),  # type: ignore[index]
                body=SLICE,
            )
            for b in kept
        }
        self.changes: list[tuple[str, str, str]] = []

    def listed(self) -> list[BoardIssue]:
        return list(self.issues.values())

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.changes.append(("label", external_id, label))
        old = self.issues[external_id]
        self.issues[external_id] = replace(old, labels=old.labels | {label})

    def remove_issue_label(self, external_id: str, label: str) -> None:
        self.changes.append(("unlabel", external_id, label))
        old = self.issues[external_id]
        self.issues[external_id] = replace(old, labels=old.labels - {label})

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.changes.append(("comment", external_id, body))


@dataclass
class Replay:
    """The stall on a fake clock: each record to the idle watch, the loop's holds after each pass."""

    trace: Path
    events: list[tuple[datetime, str, dict[str, object]]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.records = _timeline()
        self.now = _at(self.records[0])
        self.trace.write_text("", encoding="utf-8")
        self.board = Board()
        self.idle = IdleWatch(top_blocker=top_blocker)
        listed, board = self.board.listed, lambda: self.board
        self.watches = (
            timed_split_hold_watch(self.trace, listed, self.emit, now=lambda: self.now),
            split_hold_watch(self.trace, listed, board, self.emit),
            # The lift is built on the wall clock; the replay hands it its own (issue #6548).
            replace(split_lift_watch(self.trace, listed, board, self.emit), clock=lambda: self.now),
        )

    def emit(self, kind: str, payload: dict[str, object]) -> None:
        """Write one watch event on the trace, and let the idle watch see it, as the loop does."""
        self.events.append((self.now, kind, payload))
        self._append({"event_type": kind, "occurred_at": self.now.isoformat(), "payload": payload})
        for follow, more in self.idle.note(kind, payload):
            self.emit(follow, more)

    def _append(self, record: dict[str, object]) -> None:
        with self.trace.open("a", encoding="utf-8") as out:
            out.write(json.dumps(record) + "\n")

    def run(self) -> Self:
        for record in self.records:
            self.now = _at(record)
            self._append(record)
            kind, payload = str(record["event_type"]), dict(record["payload"])  # type: ignore[call-overload]
            for event, sent in self.idle.note(kind, payload):
                self.emit(event, sent)
            if kind == "loop.no_eligible":
                self._pass_ended()
        return self

    def _pass_ended(self) -> None:
        for event, sent in self.idle.pass_ended(self.now.timestamp(), free_lanes=1, ready=set(WAITING)):
            self.emit(event, sent)
        for watch in self.watches:
            watch.step()

    def of(self, kind: str) -> list[tuple[datetime, dict[str, object]]]:
        return [(at, payload) for at, seen, payload in self.events if seen == kind]


@dataclass
class Groomer:
    """An engine double for the groomer: issue #863's split fails, every other one is written.

    Its failure count and the timed holds are read from the replay's trace, at
    ``now``, as the work loop's groom step reads them from its own trace.
    """

    trace: Path
    now: datetime
    asked: list[str] = field(default_factory=list)
    proposed: list[str] = field(default_factory=list)
    #: The issues the groomer itself handed to a person; the timed hold must leave this empty.
    handed: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        holds = TimedHolds(self.trace, clock=lambda: self.now)
        self.failures = FailedProposals.from_trace(self.trace, self._hand, holds)

    def _hand(self, need: GroomNeed, _comment: str) -> None:
        self.handed.append(need.issue.external_id)

    def __call__(self, need: GroomNeed) -> bool:
        self.asked.append(need.issue.external_id)
        if need.issue.external_id == BLOCKER:
            raise ValueError(ERROR)
        return True

    def emit(self, kind: str, payload: dict[str, object]) -> None:
        if kind == "backlog.split_proposed":
            self.proposed.append(str(payload["external_id"]))

    def passes(self, board: Board, count: int) -> list[str]:
        """Let ``count`` idle lanes groom the board in turn, each one past what the last served."""
        served: set[str] = set()
        for _ in range(count):
            step = GroomStep(self, failures=self.failures)
            need = serve_groom_needs(board.listed(), step, self.emit, served=frozenset(served))
            if need is not None:
                served.add(need.issue.external_id)
        return self.proposed


@dataclass
class NightLane:
    """The idle lane of 21 December: it counts no failures, so only a hold keeps it off issue #863.

    Today's groomer also gives way after one refusal (issue #4941); this
    double leaves that out, so the replay shows what the flow watch frees alone.
    """

    asked: list[str] = field(default_factory=list)

    def __call__(self, need: GroomNeed) -> bool:
        self.asked.append(need.issue.external_id)
        if need.issue.external_id == BLOCKER:
            raise ValueError(ERROR)
        return True


@dataclass
class GroomingReplay(Replay):
    """The replay with the night's idle lane grooming at every look, before the holds run."""

    #: Each look's lane: when it looked, the issues it asked for, and what it wrote.
    looks: list[tuple[datetime, list[str], list[str]]] = field(default_factory=list)

    def _pass_ended(self) -> None:
        lane, held = NightLane(), TimedHolds(self.trace, clock=lambda: self.now)
        before = len(self.of("backlog.split_proposed"))
        serve_groom_needs([i for i in self.board.listed() if not held(i)], lane, self._groomed)
        wrote = [str(p["external_id"]) for _, p in self.of("backlog.split_proposed")[before:]]
        self.looks.append((self.now, lane.asked, wrote))
        super()._pass_ended()

    def _groomed(self, kind: str, payload: dict[str, object]) -> None:
        """Keep a written proposal on the trace; the recorded failures already stand for the lane's own."""
        if kind == "backlog.split_proposed":
            self.emit(kind, payload)


def test_the_replay_names_issue_863_as_the_blocker_within_15_minutes(tmp_path: Path) -> None:
    """Acceptance 1: ``flow.idle`` names issue #863 as the proposal the four issues wait on, in time."""
    replay = Replay(tmp_path / "trace.jsonl").run()
    [(at, spell)] = replay.of("flow.idle")
    assert at - _first_failure() <= LIMIT
    top = spell["top_blocker"]
    assert isinstance(top, dict)
    assert (top["item"], top["kind"]) == (f"#{BLOCKER}", "proposal")
    assert sorted(top["issues"]) == list(WAITING)
    assert sorted(spell["waiting"]) == list(WAITING)  # type: ignore[call-overload]


def test_the_replay_holds_issue_863_with_evidence_and_the_groomer_reaches_the_four(tmp_path: Path) -> None:
    """Acceptance 2: one timed ``flow.relieved`` holds issue #863 with its evidence; the four are groomed."""
    replay = Replay(tmp_path / "trace.jsonl").run()
    [(at, relief)] = replay.of("flow.relieved")
    assert at - _first_failure() <= LIMIT
    assert (relief["rule"], relief["item"], relief["failures"]) == (RULE, BLOCKER, 3)
    assert sorted(relief["frees"]) == list(WAITING)  # type: ignore[call-overload]
    assert datetime.fromisoformat(str(relief["held_until"])) == at + HOLD_TIME
    evidence = relief["evidence"]
    assert isinstance(evidence, dict)
    assert evidence["kind"] == "split"
    last = _records("backlog.groom_failed")[-1]["occurred_at"]
    assert evidence["last_failure"] == {"error": ERROR, "at": last}
    assert evidence["body"] == body_digest(SLICE)
    # One lane more than the four waiting issues: the held issue is still not asked for.
    groomer = Groomer(replay.trace, replay.now)
    assert groomer.passes(replay.board, len(WAITING) + 1) == list(WAITING)
    assert BLOCKER not in groomer.asked
    assert groomer.handed == []


def test_the_look_after_the_hold_grooms_one_of_the_four(tmp_path: Path) -> None:
    """Acceptance 2: until the hold every look asks for issue #863; the next look grooms a waiting issue."""
    replay = GroomingReplay(tmp_path / "trace.jsonl").run()
    [(held_at, _)] = replay.of("flow.relieved")
    before = [(asked, wrote) for at, asked, wrote in replay.looks if at <= held_at]
    assert before
    assert all(asked == [BLOCKER] and not wrote for asked, wrote in before)
    at, asked, wrote = next(look for look in replay.looks if look[0] > held_at)
    assert at - held_at <= INTERVAL
    assert BLOCKER not in asked
    assert len(wrote) == 1
    assert wrote[0] in WAITING
    assert replay.of("backlog.split_proposed")[0][0] == at


def test_the_grooming_replay_uses_stand_ins_only_and_repeats_exactly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance 3: no process, no wall clock, and two runs in one process record the same."""

    def refused(*_args: object, **_kwargs: object) -> None:
        message = "the replay must start no process and read no wall clock"
        raise AssertionError(message)

    monkeypatch.setattr(subprocess, "Popen", refused)
    monkeypatch.setattr(subprocess, "run", refused)
    first = GroomingReplay(tmp_path / "first.jsonl").run()
    second = GroomingReplay(tmp_path / "second.jsonl").run()
    assert first.events == second.events
    assert first.looks == second.looks
    assert first.trace.read_text(encoding="utf-8") == second.trace.read_text(encoding="utf-8")
    times = [at for at, _, _ in first.events]
    assert min(times) >= _at(first.records[0])
    assert max(times) <= _at(first.records[-1])


def test_the_hold_of_issue_863_undoes_itself_when_its_time_is_up(tmp_path: Path) -> None:
    """Acceptance 2: the record says how the hold ends; at ``held_until`` issue #863 is tried again."""
    replay = Replay(tmp_path / "trace.jsonl").run()
    [(at, relief)] = replay.of("flow.relieved")
    assert relief["undo"] == UNDO
    groomer = Groomer(replay.trace, at + HOLD_TIME)
    groomer.passes(replay.board, len(WAITING) + 1)
    assert groomer.asked[-1] == BLOCKER


def test_the_hold_of_issue_863_ends_at_once_when_its_body_is_rewritten(tmp_path: Path) -> None:
    """Acceptance 2: a person who rewrites issue #863 gets it groomed again without waiting for the time."""
    replay = Replay(tmp_path / "trace.jsonl").run()
    old = replay.board.issues[BLOCKER]
    replay.board.issues[BLOCKER] = replace(old, body=old.body + "\nRewritten.\n")
    groomer = Groomer(replay.trace, replay.now)
    groomer.passes(replay.board, len(WAITING) + 1)
    assert BLOCKER in groomer.asked


def test_the_replay_runs_with_no_engine_and_no_github(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Acceptance 3: no process starts, the board double is never written, only flow records appear."""

    def refused(*_args: object, **_kwargs: object) -> None:
        message = "the replay must start no process: no engine, no gh"
        raise AssertionError(message)

    monkeypatch.setattr(subprocess, "Popen", refused)
    monkeypatch.setattr(subprocess, "run", refused)
    replay = Replay(tmp_path / "trace.jsonl").run()
    assert replay.board.changes == []
    assert {kind for _, kind, _ in replay.events} == {"flow.idle", "flow.relieved"}
    assert Groomer(replay.trace, replay.now).passes(replay.board, len(WAITING)) == list(WAITING)


def test_the_excerpt_keeps_the_board_one_pass_and_the_recorded_failures() -> None:
    """The fixture holds the five issues, one pick pass, and failures of issue #863 only."""
    board = {str(r["board_issue"]["external_id"]) for r in _lines() if "board_issue" in r}  # type: ignore[index]
    assert board == {BLOCKER, *WAITING}
    assert [r["event_type"] for r in _records("loop.")][-1] == "loop.no_eligible"
    failed = _records("backlog.groom_failed")
    assert {r["payload"]["external_id"] for r in failed} == {BLOCKER}  # type: ignore[index]
    assert "/home/" not in FIXTURE.read_text(encoding="utf-8")
