"""Replay the issue #3534 stall through the flow watch and the groomer (issue #4005, epic #3611).

On 21 December the split proposal for issue #863 failed again and again,
while four issues waited for the groomer to split them. The excerpt in
``tests/fixtures/flow_replay/stall_3534.jsonl`` keeps only what the flow watch reads:
one pick pass a minute (each waiting issue's skip and the pass's end) and the
three failed proposals recorded that night. The replay runs it on a fake
clock, each record at the time it was written, through the idle watch and
the split hold the board loop runs, with a board double the hold changes.
After the replay the groomer itself walks that board, so the test sees it
pass issue #863 by and reach the four issues behind it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

from dev_org.core.observe.flow.flow.hold_failing_split import HOLD_LABEL, RULE
from dev_org.core.observe.flow.flow.owner_blocker import owner_blocker
from dev_org.core.observe.flow.flow.ready_top_blocker import no_relief_reason
from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.model.backlog.backlog_groom import GroomNeed, serve_groom_needs
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring.flow_watch import ready_blocker_watch, rework_relief, split_lift_watch
from dev_org.service.loop.loop_wiring.groom_split import split_hold_watch

FIXTURE = Path(__file__).parent / "fixtures" / "flow_replay" / "stall_3534.jsonl"
#: The failures of issue #863 recorded on 21 December, kept apart for the split hold's own tests.
RECORDED = Path(__file__).parent / "data" / "split_failures" / "3534_863_fails_21dec.jsonl"
BLOCKER = "863"
WAITING = ("2198", "3181", "3361", "3437")
LIMIT = timedelta(minutes=15)
#: The record kinds the idle watch and the split hold read from the loop.
READ_KINDS = frozenset({"loop.skipped", "loop.no_eligible", "backlog.groom_failed"})
#: A personal path or a token that must never be kept in a fixture.
_PRIVATE = re.compile(r"/home/|/Users/|gh[pousr]_[A-Za-z0-9]{8,}|github_pat_|sk-[A-Za-z0-9]{8,}|Bearer ")
SLICE = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/dev_org/core/observe/flow/flow/top_blocker.py\n\n## Depends on\n\n- nothing\n"
)


def _records(path: Path = FIXTURE) -> list[dict[str, object]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _payload(record: dict[str, object]) -> dict[str, object]:
    payload = record["payload"]
    assert isinstance(payload, dict)
    return payload


def _at(record: dict[str, object]) -> datetime:
    return datetime.fromisoformat(str(record["occurred_at"]))


def _labels(reason: str) -> frozenset[str]:
    """The labels a skip reason tells: every skipped issue waits for a split."""
    base = {"type:delivery", "needs:split", "prio:2"}
    return frozenset(base if "not labelled ready" in reason else base | {"ready"})


class Board:
    """A board double built from the excerpt's skips, changed only by the hold."""

    def __init__(self, records: list[dict[str, object]]) -> None:
        skips = [_payload(r) for r in records if r["event_type"] == "loop.skipped"]
        self.issues = {
            str(p["external_id"]): BoardIssue(
                external_id=str(p["external_id"]),
                title=f"issue {p['external_id']}",
                labels=_labels(str(p["reason"])),
                body=SLICE,
            )
            for p in skips
        }
        self.comments: list[str] = []

    def listed(self) -> list[BoardIssue]:
        return list(self.issues.values())

    def add_issue_label(self, external_id: str, label: str) -> None:
        old = self.issues[external_id]
        self.issues[external_id] = replace(old, labels=old.labels | {label})

    def remove_issue_label(self, external_id: str, label: str) -> None:
        old = self.issues[external_id]
        self.issues[external_id] = replace(old, labels=old.labels - {label})

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append(external_id)
        del body


@dataclass
class Replay:
    """The excerpt replayed record by record on a fake clock, the reliefs after each pick pass."""

    trace: Path
    records: list[dict[str, object]] = field(default_factory=_records)
    events: list[tuple[datetime, str, dict[str, object]]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.now = _at(self.records[0])
        self.trace.write_text("", encoding="utf-8")
        self.board = Board(self.records)
        self.idle = IdleWatch(top_blocker=top_blocker)
        self.hold = split_hold_watch(self.trace, self.board.listed, lambda: self.board, self.emit)
        self.ready: set[str] = set()

    def emit(self, kind: str, payload: dict[str, object]) -> None:
        """Write one watch event on the trace, and let the idle watch see it."""
        self.events.append((self.now, kind, payload))
        self._append({"event_type": kind, "occurred_at": self.now.isoformat(), "payload": payload})
        for follow, more in self.idle.note(kind, payload):
            self.emit(follow, more)

    def _append(self, record: dict[str, object]) -> None:
        with self.trace.open("a", encoding="utf-8") as out:
            out.write(json.dumps(record) + "\n")

    def run(self) -> Replay:
        for record in self.records:
            self.now = _at(record)
            self._append(record)
            self._read(str(record["event_type"]), _payload(record))
        return self

    def _read(self, kind: str, payload: dict[str, object]) -> None:
        if kind == "loop.skipped" and "not labelled ready" not in str(payload.get("reason")):
            self.ready.add(str(payload["external_id"]))
        for event, sent in self.idle.note(kind, payload):
            self.emit(event, sent)
        if kind == "loop.no_eligible":
            ready, self.ready = self.ready, set()
            for event, sent in self.idle.pass_ended(self.now.timestamp(), free_lanes=1, ready=ready):
                self.emit(event, sent)
            self.hold.step()

    def of(self, kind: str) -> list[tuple[datetime, dict[str, object]]]:
        return [(at, payload) for at, seen, payload in self.events if seen == kind]


@dataclass
class LoopReplay(Replay):
    """The replay with every watch the board loop runs beside the hold, built as the loop builds them."""

    def __post_init__(self) -> None:
        super().__post_init__()
        self.idle = IdleWatch(
            top_blocker=top_blocker,
            no_relief=lambda top: no_relief_reason(top, self.board.listed()),
            owner_blocker=owner_blocker,
        )
        listed, board = self.board.listed, lambda: self.board
        self.others = (
            split_lift_watch(self.trace, listed, board, self.emit),
            ready_blocker_watch(self.trace, listed, board, self.emit),
        )
        #: The rework relief, which keeps a limit of its own; nothing was sent back that night.
        self.rework = replace(rework_relief(), clock=lambda: self.now)

    def _read(self, kind: str, payload: dict[str, object]) -> None:
        super()._read(kind, payload)
        if kind == "loop.no_eligible":
            self.rework(self.board.listed(), object(), self.emit)
            for watch in self.others:
                watch.step()


@dataclass
class Groomer:
    """An engine double for the groomer: issue #863's split fails, every other one is written."""

    asked: list[str] = field(default_factory=list)
    emitted: list[tuple[str, dict[str, object]]] = field(default_factory=list)

    def __call__(self, need: GroomNeed) -> bool:
        self.asked.append(need.issue.external_id)
        if need.issue.external_id == BLOCKER:
            error = "the engine's split proposal has no parts"
            raise ValueError(error)
        return True

    def emit(self, kind: str, payload: dict[str, object]) -> None:
        self.emitted.append((kind, payload))

    def passes(self, board: Board, count: int) -> list[str]:
        """Let ``count`` idle lanes groom the board in turn, each one past what the last served."""
        served: set[str] = set()
        for _ in range(count):
            need = serve_groom_needs(board.listed(), self, self.emit, served=frozenset(served))
            if need is not None:
                served.add(need.issue.external_id)
        return [str(p["external_id"]) for kind, p in self.emitted if kind == "backlog.split_proposed"]


def _first_failure() -> datetime:
    return min(_at(r) for r in _records() if r["event_type"] == "backlog.groom_failed")


def test_the_stall_excerpt_keeps_only_what_the_flow_watch_reads() -> None:
    """Acceptance 1: the excerpt is short, private-free, and holds the night's recorded failures."""
    records, text = _records(), FIXTURE.read_text(encoding="utf-8")
    assert _PRIVATE.search(text) is None
    assert all(set(r) == {"event_type", "occurred_at", "payload"} for r in records)
    assert {str(r["event_type"]) for r in records} == READ_KINDS
    failed = [r for r in records if r["event_type"] == "backlog.groom_failed"]
    assert failed == _records(RECORDED)[: len(failed)]
    assert {_payload(r)["external_id"] for r in failed} == {BLOCKER}
    skipped = {str(_payload(r)["external_id"]) for r in records if r["event_type"] == "loop.skipped"}
    assert skipped == {BLOCKER, *WAITING}
    assert max(map(_at, records)) - min(map(_at, records)) <= LIMIT + timedelta(minutes=1)


def test_the_replay_names_issue_863_as_the_blocker_within_15_minutes(tmp_path: Path) -> None:
    """Acceptance 2: ``flow.idle`` names issue #863 within 15 minutes of its first failed proposal."""
    replay = Replay(tmp_path / "follow.jsonl").run()
    [(at, spell)] = replay.of("flow.idle")
    top = spell["top_blocker"]
    assert isinstance(top, dict)
    assert top["item"] == f"#{BLOCKER}"
    assert top["kind"] == "proposal"
    assert sorted(top["issues"]) == list(WAITING)
    assert sorted(spell["waiting"]) == list(WAITING)  # type: ignore[call-overload]
    assert at - _first_failure() <= LIMIT


def test_the_replay_holds_issue_863_and_the_groomer_reaches_the_four(tmp_path: Path) -> None:
    """Acceptance 3: ``flow.relieved`` holds issue #863 by its rule, and the groomer reaches the four."""
    replay = Replay(tmp_path / "follow.jsonl").run()
    [(at, relief)] = replay.of("flow.relieved")
    assert relief["rule"] == RULE
    assert relief["item"] == BLOCKER
    assert sorted(relief["frees"]) == list(WAITING)  # type: ignore[call-overload]
    assert at - _first_failure() <= LIMIT
    assert HOLD_LABEL in replay.board.issues[BLOCKER].labels
    assert replay.board.comments == [BLOCKER]
    groomer = Groomer()
    assert groomer.passes(replay.board, len(WAITING)) == list(WAITING)
    assert BLOCKER not in groomer.asked


def test_the_loops_other_reliefs_leave_the_hold_and_the_four_in_place(tmp_path: Path) -> None:
    """With the lift and ready reliefs beside the hold, as the loop runs them, issue #863 stays held."""
    replay = LoopReplay(tmp_path / "follow.jsonl").run()
    [(_, spell)] = replay.of("flow.idle")
    top = spell["top_blocker"]
    assert isinstance(top, dict)
    assert top["item"] == f"#{BLOCKER}"
    [(at, relief)] = replay.of("flow.relieved")
    assert (relief["rule"], relief["item"]) == (RULE, BLOCKER)
    assert at - _first_failure() <= LIMIT
    assert HOLD_LABEL in replay.board.issues[BLOCKER].labels
    assert "ready" not in replay.board.issues[BLOCKER].labels
    assert Groomer().passes(replay.board, len(WAITING)) == list(WAITING)


def test_the_hold_of_issue_863_acts_before_any_other_relief(tmp_path: Path) -> None:
    """Every relief the loop runs looks at its last look inside its limit; the hold still comes first."""
    replay = LoopReplay(tmp_path / "follow.jsonl").run()
    acts = [(p.get("rule"), p.get("item")) for _, kind, p in replay.events if kind == "flow.relieved"]
    assert acts == [(RULE, BLOCKER)]


def test_without_the_hold_the_groomer_keeps_asking_for_issue_863() -> None:
    """The stall itself: on the board before the hold, every idle lane fails on issue #863 again."""
    board = Board(_records())
    groomer = Groomer()
    assert groomer.passes(board, len(WAITING)) == []
    assert groomer.asked == [BLOCKER] * len(WAITING)
