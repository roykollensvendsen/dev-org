"""Replay the three December stalls of epic #3611 through the flow watch (issue #3965).

Issue #3534 (a split proposal that kept failing), issue #3541 (rework skipped
behind a pending split) and issue #3606 (seven issues waiting on one never
marked ready) are kept as shortened trace excerpts with the board each one
needs, under ``tests/fixtures/flow_stalls/``. Each is replayed minute by minute
on a fake clock through the idle watch and the three reliefs the board loop
runs, with no engine anywhere: the watch must name the stall as ``flow.idle``
and relieve it with ``flow.relieved`` within 15 minutes of its start.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from dev_org.core.observe.flow.flow.idle_relief import ReworkRelief
from dev_org.core.observe.flow.flow.ready_top_blocker import no_relief_reason
from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring.flow_watch import ready_blocker_watch
from dev_org.service.loop.loop_wiring.groom_split import split_hold_watch

FIXTURES = Path(__file__).parent / "fixtures" / "flow_stalls"
STALLS = ("3534", "3541", "3606")
LIMIT = timedelta(minutes=15)
#: The only records the replay may write: the watch's own, never an engine's attempt.
WATCH_EVENTS = frozenset({"flow.idle", "flow.idle_ended", "flow.relieved"})
SLICE = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/dev_org/core/observe/flow/flow/top_blocker.py\n\n## Depends on\n\n- nothing\n"
)


def load(issue: str) -> dict[str, object]:
    """The fixture of one stall, found by the issue it was reported in."""
    [path] = FIXTURES.glob(f"{issue}_*.json")
    stall: dict[str, object] = json.loads(path.read_text(encoding="utf-8"))
    return stall


def _issue(entry: dict[str, object]) -> BoardIssue:
    body = str(entry.get("body") or "")
    return BoardIssue(
        external_id=str(entry["external_id"]),
        title=f"issue {entry['external_id']}",
        labels=frozenset(str(label) for label in entry.get("labels") or []),  # type: ignore[attr-defined]
        body=SLICE if body == "slice" else body,
        has_open_pr=bool(entry.get("has_open_pr")),
        ready_by_operator=bool(entry.get("has_open_pr")),
    )


class Board:
    """A board double holding the fixture's issues, changed only by the reliefs."""

    def __init__(self, entries: list[dict[str, object]]) -> None:
        self.issues = {str(e["external_id"]): _issue(e) for e in entries}

    def listed(self) -> list[BoardIssue]:
        return list(self.issues.values())

    def add_issue_label(self, external_id: str, label: str) -> None:
        old = self.issues[external_id]
        self.issues[external_id] = replace(old, labels=old.labels | {label})

    def remove_issue_label(self, external_id: str, label: str) -> None:
        old = self.issues[external_id]
        self.issues[external_id] = replace(old, labels=old.labels - {label})

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id, body


@dataclass
class _Retry:
    """The loop's sent-back step: each rework withheld until its pull request is pushed."""

    withheld: dict[str, str] = field(default_factory=dict)


@dataclass
class Replay:
    """One stall replayed on a fake clock through the idle watch and the loop's reliefs."""

    stall: dict[str, object]
    trace: Path
    now: datetime = field(init=False)
    events: list[tuple[datetime, str, dict[str, object]]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.start = datetime.fromisoformat(str(self.stall["start"]))
        self.now = self.start
        self.board = Board(self.stall["board"])  # type: ignore[arg-type]
        self.records: list[dict[str, object]] = list(self.stall["trace"])  # type: ignore[call-overload]
        self.written = 0
        self.trace.write_text("", encoding="utf-8")
        self.idle = IdleWatch(
            top_blocker=top_blocker, no_relief=lambda top: no_relief_reason(top, self.board.listed())
        )
        self.rework = ReworkRelief(clock=lambda: self.now)
        sent_back: dict[str, str] = self.stall["sent_back"]  # type: ignore[assignment]
        awaits = {
            key: f"PR #{pr}'s review was already sent back; it awaits a push" for key, pr in sent_back.items()
        }
        self.retry = _Retry(withheld=awaits)
        self.hold = split_hold_watch(self.trace, self.board.listed, lambda: self.board, self.emit)
        self.ready = ready_blocker_watch(self.trace, self.board.listed, lambda: self.board, self.emit)

    def emit(self, kind: str, payload: dict[str, object]) -> None:
        """Record one event on the trace, and let the idle watch see a relief it brings."""
        self.events.append((self.now, kind, payload))
        self._append({"event_type": kind, "occurred_at": self.now.isoformat(), "payload": payload})
        for follow, more in self.idle.note(kind, payload):
            self.emit(follow, more)

    def _append(self, record: dict[str, object]) -> None:
        with self.trace.open("a", encoding="utf-8") as out:
            out.write(json.dumps(record) + "\n")

    def _due(self) -> list[dict[str, object]]:
        due = [r for r in self.records if datetime.fromisoformat(str(r["occurred_at"])) <= self.now]
        return [r for r in due if r["event_type"] != "loop.skipped"]

    def minute(self, minute: int) -> None:
        """One pick pass and one round of the reliefs, ``minute`` minutes into the stall."""
        self.now = self.start + timedelta(minutes=minute)
        for record in self._due()[self.written :]:
            self._append(record)
            self.written += 1
        skips = [r["payload"] for r in self.records if r["event_type"] == "loop.skipped"]
        for payload in skips:
            self.idle.note("loop.skipped", payload)  # type: ignore[arg-type]
        ready = {str(p["external_id"]) for p in skips}  # type: ignore[index]
        for kind, payload in self.idle.pass_ended(minute * 60.0, free_lanes=2, ready=ready):
            self.emit(kind, payload)
        self.hold.step()
        self.ready.step()
        self.rework(self.board.listed(), self.retry, self.emit)

    def first(self, kind: str) -> datetime | None:
        return next((at for at, seen, _ in self.events if seen == kind), None)


def test_the_stall_fixtures_load() -> None:
    """Acceptance 1: each stall keeps its trace excerpt and the board it needs."""
    for issue in STALLS:
        stall = load(issue)
        assert stall["issue"] == issue
        records: list[dict[str, object]] = stall["trace"]  # type: ignore[assignment]
        assert any(r["event_type"] == "loop.skipped" for r in records)
        start = datetime.fromisoformat(str(stall["start"]))
        assert all(datetime.fromisoformat(str(r["occurred_at"])) >= start for r in records)
        board = Board(stall["board"]).listed()  # type: ignore[arg-type]
        assert board
        skipped = {str(r["payload"]["external_id"]) for r in records if r["event_type"] == "loop.skipped"}  # type: ignore[index]
        assert skipped <= {issue.external_id for issue in board}


@pytest.mark.parametrize("issue", STALLS)
def test_each_december_stall_is_relieved_within_15_minutes(issue: str, tmp_path: Path) -> None:
    """Acceptance 2: replayed on a fake clock, the stall is named and relieved within 15 minutes."""
    replay = Replay(load(issue), tmp_path / "follow.jsonl")
    for minute in range(int(LIMIT.total_seconds() // 60) + 1):
        replay.minute(minute)
    idle, relieved = replay.first("flow.idle"), replay.first("flow.relieved")
    assert idle is not None
    assert relieved is not None
    assert idle - replay.start <= LIMIT
    assert relieved - replay.start <= LIMIT
    assert {kind for _, kind, _ in replay.events} <= WATCH_EVENTS
    rules = {payload.get("rule") for _, kind, payload in replay.events if kind == "flow.relieved"}
    assert replay.stall["relief_rule"] in rules
