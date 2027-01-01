"""Replay the two waiting stalls of epic #3611 from their trace excerpts (issue #4006).

In issue #3541, PR #3345 and PR #3358 were sent back but not reworked for
eleven hours, because their issues waited for a split. In issue #3606, seven
ready issues waited on issue #3325, which nobody had labelled ready. The trace
records the flow watch reads from those days are kept under
``tests/fixtures/flow_replay/``; each is replayed minute by minute on a fake clock
through the idle watch, the two reliefs the board loop runs, and the idle
lesson behind them. The board each stall needs is written out below.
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
from dev_org.core.observe.flow.flow.unexplained_idle import GRACE
from dev_org.core.observe.flow.flow.unexplained_idle import UnexplainedIdle as IdleLesson
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.model.board.board import BoardIssue
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL
from dev_org.service.loop.loop_wiring.flow_watch import ready_blocker_watch

FIXTURES = (Path(__file__).resolve().parents[7] / "tests") / "fixtures" / "flow_replay"
LIMIT = timedelta(minutes=15)
#: The record kinds the flow watch reads from a trace.
READ_KINDS = frozenset({"loop.skipped", "loop.no_eligible", "loop.retry_after_review"})
SLICE = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/dev_org/core/observe/flow/flow/top_blocker.py\n\n## Depends on\n\n- nothing\n"
)
SPLIT_HELD = frozenset({"ready", "type:delivery", NEEDS_SPLIT_LABEL, "prio:2"})
#: Each stall: its board as (issue, labels, open PR), and what its ``flow.idle`` must name.
STALLS: dict[str, tuple[list[tuple[str, frozenset[str], bool]], list[str]]] = {
    "3541": ([("3303", SPLIT_HELD, True), ("3181", SPLIT_HELD, True)], ["PR #3345", "PR #3358"]),
    "3606": (
        [("3325", frozenset(), False)]
        + [
            (key, frozenset({"ready"}), False)
            for key in ("3454", "3471", "3472", "3489", "3490", "3491", "3492")
        ],
        ["#3325"],
    ),
}


def records(issue: str) -> list[dict[str, object]]:
    """The kept trace excerpt of one stall, in its order."""
    lines = (FIXTURES / f"stall_{issue}.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _at(record: dict[str, object]) -> datetime:
    return datetime.fromisoformat(str(record["occurred_at"]))


class Board:
    """A board double holding the stall's issues, changed only by the reliefs."""

    def __init__(self, issue: str) -> None:
        self.issues = {
            key: BoardIssue(
                external_id=key,
                title=f"issue {key}",
                labels=labels,
                body=SLICE,
                has_open_pr=pr,
                ready_by_operator=pr,
            )
            for key, labels, pr in STALLS[issue][0]
        }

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


class LessonBoard:
    """A board that only remembers the lesson issues filed and the comments written on it."""

    def __init__(self) -> None:
        self.filed: list[str] = []
        self.commented: list[str] = []

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        del label
        return []

    def fetch_changes(self) -> list[dict[str, object]]:
        return []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del body, labels, milestone
        self.filed.append(title)
        return str(len(self.filed))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del body
        self.commented.append(external_id)


@dataclass
class _Retry:
    """The loop's sent-back step: each released rework withheld until its pull request is pushed."""

    withheld: dict[str, str] = field(default_factory=dict)


@dataclass
class Replay:
    """One stall replayed on a fake clock through the idle watch, the loop's reliefs and the lesson."""

    issue: str
    trace: Path
    events: list[tuple[datetime, str, dict[str, object]]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.records = records(self.issue)
        # The stall starts at its first skip; a send-back before it is already on the trace.
        self.start = min(_at(r) for r in self.records if r["event_type"] == "loop.skipped")
        self.now = self.start
        self.fed = 0
        self.skips: dict[str, dict[str, object]] = {}
        self.board, self.lessons = Board(self.issue), LessonBoard()
        self.lesson = IdleLesson(board=self.lessons)
        self.retry = _Retry()
        self.trace.write_text("", encoding="utf-8")
        self.idle = IdleWatch(
            top_blocker=top_blocker, no_relief=lambda top: no_relief_reason(top, self.board.listed())
        )
        self.rework = ReworkRelief(clock=lambda: self.now)
        self.ready = ready_blocker_watch(self.trace, self.board.listed, lambda: self.board, self.emit)

    def emit(self, kind: str, payload: dict[str, object]) -> None:
        """Record one event on the trace, and pass it to the idle watch and the lesson, as the loop does."""
        self.events.append((self.now, kind, payload))
        self._append({"event_type": kind, "occurred_at": self.now.isoformat(), "payload": payload})
        self.lesson.on_event(kind, payload, self.now)
        for follow, more in self.idle.note(kind, payload):
            self.emit(follow, more)

    def _append(self, record: dict[str, object]) -> None:
        with self.trace.open("a", encoding="utf-8") as out:
            out.write(json.dumps(record) + "\n")

    def _feed(self, record: dict[str, object]) -> None:
        """Hand one kept record on as the loop wrote it, remembering each issue's skip and send-back."""
        payload = dict(record["payload"])  # type: ignore[call-overload]
        kind = str(record["event_type"])
        if kind == "loop.skipped":
            self.skips[str(payload["external_id"])] = payload
        if kind == "loop.retry_after_review":
            why = f"PR #{payload['pr']}'s review was already sent back; it awaits a push"
            self.retry.withheld[str(payload["external_id"])] = why
        self._append(record)
        self.idle.note(kind, payload)

    def minute(self, minute: int) -> None:
        """One pick pass and one round of the reliefs, ``minute`` minutes into the stall."""
        self.now = self.start + timedelta(minutes=minute)
        due = [r for r in self.records[self.fed :] if _at(r) <= self.now]
        for record in due:
            self._feed(record)
        self.fed += len(due)
        for payload in self.skips.values():  # each pass skips the same issues again
            self.idle.note("loop.skipped", payload)
        for kind, payload in self.idle.pass_ended(minute * 60.0, free_lanes=2, ready=set(self.skips)):
            self.emit(kind, payload)
        self.ready.step()
        self.rework(self.board.listed(), self.retry, self.emit)

    def run(self) -> Replay:
        """Replay the whole limit, then let the loop run on past the lesson's grace."""
        for minute in range(int(LIMIT.total_seconds() // 60) + 1):
            self.minute(minute)
        self.lesson.on_event("", {}, self.now + GRACE)
        return self

    def first(self, kind: str) -> tuple[datetime, dict[str, object]]:
        return next((at, payload) for at, seen, payload in self.events if seen == kind)

    def relieved(self) -> list[dict[str, object]]:
        return [payload for _, kind, payload in self.events if kind == "flow.relieved"]


@pytest.mark.parametrize("issue", sorted(STALLS))
def test_the_kept_excerpts_hold_only_what_the_flow_watch_reads(issue: str) -> None:
    """Acceptance 1: each excerpt is cut down to the records the flow watch reads."""
    kept = records(issue)
    assert all(set(r) == {"event_type", "occurred_at", "payload"} for r in kept)
    assert {str(r["event_type"]) for r in kept} <= READ_KINDS
    assert max(map(_at, kept)) - min(map(_at, kept)) <= LIMIT
    skipped = {str(r["payload"]["external_id"]) for r in kept if r["event_type"] == "loop.skipped"}  # type: ignore[index]
    assert skipped <= {key for key, _, _ in STALLS[issue][0]}


@pytest.mark.parametrize("issue", sorted(STALLS))
def test_each_replay_names_its_blocking_item_within_15_minutes(issue: str, tmp_path: Path) -> None:
    """Acceptance 2: on a fake clock each stall records ``flow.idle`` naming what it waits on."""
    replay = Replay(issue, tmp_path / "trace.jsonl").run()
    at, idle = replay.first("flow.idle")
    assert at - replay.start <= LIMIT
    named = [*idle["sent_back"], str(idle["blocker"])]  # type: ignore[misc]
    assert all(item in named for item in STALLS[issue][1])


def test_the_sent_back_stall_is_relieved_by_releasing_the_rework(tmp_path: Path) -> None:
    """Acceptance 3, issue #3541: both reworks are released, the release undoes, and no lesson is filed."""
    replay = Replay("3541", tmp_path / "trace.jsonl").run()
    relieved = replay.relieved()
    assert {(p["action"], p["pr"]) for p in relieved} == {("release-rework", 3345), ("release-rework", 3358)}
    assert replay.first("flow.relieved")[0] - replay.start <= LIMIT
    released = replay.rework(replay.board.listed(), replay.retry, replay.emit)
    assert all(NEEDS_SPLIT_LABEL not in issue.labels for issue in released)
    replay.rework.undo("3303")
    again = {i.external_id: i for i in replay.rework(replay.board.listed(), replay.retry, replay.emit)}
    assert NEEDS_SPLIT_LABEL in again["3303"].labels
    assert replay.lessons.filed == []
    assert replay.lessons.commented == []


def test_the_unready_blocker_stall_is_relieved_by_marking_it_ready(tmp_path: Path) -> None:
    """Acceptance 3, issue #3606: issue #3325 is marked ready, undoably, and no lesson is filed."""
    replay = Replay("3606", tmp_path / "trace.jsonl").run()
    [relief] = replay.relieved()
    assert relief["item"] == "#3325"
    assert replay.first("flow.relieved")[0] - replay.start <= LIMIT
    assert "ready" in replay.board.issues["3325"].labels
    evidence = relief["evidence"]
    assert isinstance(evidence, dict)
    assert evidence["undo"]
    replay.board.remove_issue_label("3325", str(evidence["label"]))
    assert replay.board.issues["3325"].labels == frozenset()
    assert replay.lessons.filed == []
    assert replay.lessons.commented == []
