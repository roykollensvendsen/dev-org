"""Replay the stall of issue #3606 from its trace, pass by pass, through the flow watch (issue #4097).

On 24 December seven ready issues waited on issue #3325, which nobody had
labelled ready, while lanes stood free. The kept excerpt under
``tests/fixtures/flow/`` holds the board beside one real pick pass of that
morning: the same seven issues skipped, then ``loop.no_eligible``. It holds no
paths or secrets. Each later pass repeats that pass at the loop's 60-second
pick interval. The replay feeds each pass to the idle watch on a fake clock
taken from the records, then runs the ready relief the board loop runs, as
``loop_wiring/flow_watch.py`` builds it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

from dev_org.core.observe.flow.flow.ready_top_blocker import RULE, UNDO_HINT, no_relief_reason
from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring.flow_watch import ready_blocker_watch

FIXTURE = (Path(__file__).resolve().parents[7] / "tests") / "fixtures" / "flow" / "stall_3606.jsonl"
LIMIT = timedelta(minutes=15)
BLOCKER = "3325"
WAITING = ("3454", "3471", "3472", "3489", "3490", "3491", "3492")
#: A personal path, an email address or a token that must never be kept in a fixture.
_PRIVATE = re.compile(
    r"/home/|/Users/|@[a-z0-9-]+\.[a-z]|gh[pousr]_[A-Za-z0-9]{8,}|github_pat_|sk-[A-Za-z0-9]{8,}"
)
SLICE = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/dev_org/core/observe/flow/flow/top_blocker.py\n\n## Depends on\n\n- nothing\n"
)


#: The loop's pick interval, at which the real pass is repeated.
INTERVAL = timedelta(seconds=60)


def records() -> list[dict[str, object]]:
    """The kept trace records, in their order, without the board lines beside them."""
    lines = FIXTURE.read_text(encoding="utf-8").splitlines()
    return [record for record in map(json.loads, filter(str.strip, lines)) if "event_type" in record]


def _at(record: dict[str, object]) -> datetime:
    return datetime.fromisoformat(str(record["occurred_at"]))


def _shifted(record: dict[str, object], by: timedelta) -> dict[str, object]:
    return record | {"occurred_at": (_at(record) + by).isoformat()}


def _passes(kept: list[dict[str, object]]) -> list[list[dict[str, object]]]:
    """The kept pass, then that pass again at each pick interval until the limit has passed."""
    repeats = int(LIMIT / INTERVAL) + 1
    return [[_shifted(record, INTERVAL * n) for record in kept] for n in range(repeats + 1)]


class Board:
    """A board double with the stall's issues; it remembers every change asked of it."""

    def __init__(self) -> None:
        unready = [(BLOCKER, frozenset[str]())]
        ready = [(key, frozenset({"ready"})) for key in WAITING]
        self.issues = {
            key: BoardIssue(external_id=key, title=f"issue {key}", labels=labels, body=SLICE)
            for key, labels in unready + ready
        }
        self.changes: list[tuple[str, str]] = []

    def listed(self) -> list[BoardIssue]:
        return list(self.issues.values())

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.changes.append((external_id, label))
        old = self.issues[external_id]
        self.issues[external_id] = replace(old, labels=old.labels | {label})

    def remove_issue_label(self, external_id: str, label: str) -> None:
        old = self.issues[external_id]
        self.issues[external_id] = replace(old, labels=old.labels - {label})


@dataclass
class Replay:
    """The stall on a fake clock: each pass to the idle watch, then one round of the ready relief."""

    trace: Path
    events: list[tuple[datetime, str, dict[str, object]]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.kept = records()
        # The lanes first stand idle when the first pass ends with nothing picked.
        self.start = _at(next(r for r in self.kept if r["event_type"] == "loop.no_eligible"))
        self.now = self.start
        self.board = Board()
        self.trace.write_text("", encoding="utf-8")
        self.idle = IdleWatch(
            top_blocker=top_blocker, no_relief=lambda top: no_relief_reason(top, self.board.listed())
        )
        self.ready = ready_blocker_watch(self.trace, self.board.listed, lambda: self.board, self.emit)

    def emit(self, kind: str, payload: dict[str, object]) -> None:
        """Record one event on the trace and pass it to the idle watch, as the loop does."""
        self.events.append((self.now, kind, payload))
        self._append({"event_type": kind, "occurred_at": self.now.isoformat(), "payload": payload})
        for follow, more in self.idle.note(kind, payload):
            self.emit(follow, more)

    def _append(self, record: dict[str, object]) -> None:
        with self.trace.open("a", encoding="utf-8") as out:
            out.write(json.dumps(record) + "\n")

    def run(self) -> Replay:
        """Feed every kept pass, closing each at its own moment with the lanes free."""
        for one in _passes(self.kept):
            self.now = _at(one[-1])
            for record in one:
                self._append(record)
                self.idle.note(str(record["event_type"]), dict(record["payload"]))  # type: ignore[call-overload]
            elapsed = (self.now - self.start).total_seconds()
            for kind, payload in self.idle.pass_ended(elapsed, free_lanes=2, ready=set(WAITING)):
                self.emit(kind, payload)
            self.ready.step()
        return self

    def of(self, kind: str) -> list[tuple[datetime, dict[str, object]]]:
        return [(at, payload) for at, seen, payload in self.events if seen == kind]


def test_the_kept_excerpt_is_the_stall_with_nothing_private(tmp_path: Path) -> None:
    """Acceptance 1: the excerpt holds only the loop's skips of the seven issues, with nothing private."""
    kept = records()
    assert all(set(r) == {"event_type", "occurred_at", "payload"} for r in kept)
    assert {str(r["event_type"]) for r in kept} == {"loop.skipped", "loop.no_eligible"}
    skipped = {str(r["payload"]["external_id"]) for r in kept if r["event_type"] == "loop.skipped"}  # type: ignore[index]
    assert skipped == set(WAITING)
    assert not _PRIVATE.search(FIXTURE.read_text(encoding="utf-8"))
    replay = Replay(tmp_path / "trace.jsonl").run()
    passes = _passes(kept)
    assert replay.now - replay.start > LIMIT
    fed = sum(map(len, passes))
    assert len(replay.trace.read_text(encoding="utf-8").splitlines()) == fed + len(replay.events)


def test_the_replay_names_issue_3325_within_15_minutes(tmp_path: Path) -> None:
    """Acceptance 2: one ``flow.idle`` names issue #3325 as top blocker within 15 idle minutes."""
    replay = Replay(tmp_path / "trace.jsonl").run()
    [(at, idle)] = replay.of("flow.idle")
    assert at - replay.start <= LIMIT
    top = idle["top_blocker"]
    assert isinstance(top, dict)
    assert top["item"] == f"#{BLOCKER}"
    assert "no_relief" not in idle


def test_the_replay_relieves_the_stall_by_rule_without_an_engine(tmp_path: Path) -> None:
    """Acceptance 3: one ``flow.relieved`` names the rule and the seven issues; only a label is written."""
    replay = Replay(tmp_path / "trace.jsonl").run()
    [(at, relief)] = replay.of("flow.relieved")
    assert at - replay.start <= LIMIT
    assert relief["rule"] == RULE
    assert relief["item"] == f"#{BLOCKER}"
    assert sorted(str(key).removeprefix("#") for key in relief["frees"]) == list(WAITING)  # type: ignore[attr-defined]
    evidence = relief["evidence"]
    assert isinstance(evidence, dict)
    assert evidence["label"] == "ready"
    # No engine is handed to the watch: its only effects are one label and flow records on the trace.
    assert replay.board.changes == [(BLOCKER, "ready")]
    assert {kind for _, kind, _ in replay.events} == {"flow.idle", "flow.relieved"}


def test_the_replay_relief_names_its_undo_and_undoing_it_restores_the_board(tmp_path: Path) -> None:
    """Acceptance 3: the evidence says how to take the label back, and doing so leaves the board as before."""
    before = Board().listed()
    replay = Replay(tmp_path / "trace.jsonl").run()
    [(_, relief)] = replay.of("flow.relieved")
    evidence = relief["evidence"]
    assert isinstance(evidence, dict)
    assert evidence["undo"] == UNDO_HINT
    assert f"`{evidence['label']}`" in UNDO_HINT
    replay.board.remove_issue_label(BLOCKER, str(evidence["label"]))
    assert replay.board.listed() == before
