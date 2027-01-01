"""Each started issue's way through the flow, read from the loop's trace (issue #1824).

The flow has five steps: queue, work, checks, merge and main. An issue is
started once a lane picks it, and it is not done until its work is in main.
Every event that moves it is a move from one step to another; a visit to a
step is counted by the move into it, so the visits at a step always equal
the moves into it. A move to the same step or an earlier one is a move back,
and it carries its reason. The reader follows the trace over its whole
history, as the demo's ``flow_build.py`` did, and reads only new lines on
each later call. The demo asked GitHub which pull requests merged; here the
merges the trace has no record of come from :mod:`dev_org.core.observe.flow.flow.unrecorded`.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from operator import itemgetter
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow import unrecorded

if TYPE_CHECKING:
    from pathlib import Path

QUEUE, WORK, CHECKS, MERGE, MAIN = "queue", "work", "checks", "merge", "main"
STEPS = (QUEUE, WORK, CHECKS, MERGE, MAIN)

#: An issue in main for longer than this is done and leaves the list.
DONE_AFTER = timedelta(hours=1)
#: An issue nothing has moved for this long has been let go of; it leaves the list.
QUIET_AFTER = timedelta(days=1)
#: The tries at which a row turns red.
MANY_TRIES = 3

#: What a pull request's event means: the step it moves the issue to, and why.
PR_MOVES: dict[str, tuple[str, str]] = {
    "delivery.waiting_on_ci": (CHECKS, ""),
    "delivery.ready_on_ci": (CHECKS, ""),
    "merge.conflict_returned": (CHECKS, "conflict with main"),
    "ci.red_swept": (QUEUE, "checks failed"),
    "merge.armed": (MERGE, ""),
    "merge.waits_for_likeness": (MERGE, ""),
    "pr.merged": (MAIN, ""),
    # Written only when the issue was closed by another pull request that merged.
    "merge.superseded_closed": (MAIN, ""),
}

#: A pull request closed without a merge sends its issue back to the queue, and why.
PR_CLOSED: dict[str, str] = {
    "ci.red_partial_released": "checks failed",
    "merge.released": "unfinished, tried again",
    "delivery.draft_closed": "draft closed",
    "merge.dead_draft_closed": "draft closed",
    unrecorded.GONE: "PR closed",
}

#: Words in a delivery's end that say why it went back to the queue.
END_REASONS = (
    ("draft", "out of time"),
    ("No commits between", "nothing new"),
    ("pr-body check", "PR text refused"),
    ("conflict", "conflict with main"),
)

#: Why an issue went back when its event gave no reason, by the step it went back to.
PLAIN_BACKS = {CHECKS: "updated, checked again", WORK: "draft continued"}

#: Only lines naming one of these events are parsed; the rest are skipped unread.
WANTED = frozenset(
    name.encode()
    for name in (
        "loop.picked",
        "delivery.ended",
        "issue.closed",
        unrecorded.OPENED,
        unrecorded.QUEUE_LOOK,
        *PR_MOVES,
        *PR_CLOSED,
    )
)
#: The key every trace line names its event under.
KIND_KEY = b'"event_type": "'


@dataclass(frozen=True)
class Move:
    """One move of an issue: from a step (none at its start) to a step, when, and why."""

    to: str
    at: str
    came_from: str | None = None
    why: str = ""

    @property
    def back(self) -> bool:
        """True for a move to the same step or an earlier one."""
        return self.came_from is not None and STEPS.index(self.to) <= STEPS.index(self.came_from)


@dataclass
class IssueFlow:
    """One started issue: its title, every move it made, and whether it was closed."""

    issue: int
    title: str = ""
    moves: list[Move] = field(default_factory=list)
    closed: bool = False

    @property
    def step(self) -> str:
        """The step the issue is at now."""
        return self.moves[-1].to if self.moves else QUEUE

    @property
    def since(self) -> str:
        """When the issue came to the step it is at, as the trace wrote it."""
        return self.moves[-1].at if self.moves else ""

    def visits(self) -> Counter[str]:
        """How often the issue was at each step: one visit for each move into it."""
        return Counter(m.to for m in self.moves)

    @property
    def tries(self) -> int:
        """How often a lane took the issue up."""
        return self.visits()[WORK]

    def backs(self) -> list[tuple[str, str, str, int]]:
        """Each way the issue went back: from, to, why, and how often, the most frequent first."""
        found = Counter((m.came_from or QUEUE, m.to, m.why) for m in self.moves if m.back)
        return [(a, b, why, n) for (a, b, why), n in found.most_common()]

    def go(self, step: str, at: str, why: str = "") -> None:
        """Move to ``step``; staying at the same step is another look, not a new visit."""
        if not self.moves:
            self.moves.append(Move(QUEUE, at))
        here = self.step
        if step == here and step != WORK:
            return
        move = Move(step, at, here, why)
        if move.back and not why:
            move = Move(step, at, here, plain_back(here, step))
        self.moves.append(move)


def plain_back(came_from: str, to: str) -> str:
    """Why an issue went back when its event gave no reason."""
    return "next part" if came_from == MAIN else PLAIN_BACKS.get(to, "picked again")


def end_reason(reason: str) -> str:
    """Why a delivery that opened no pull request sent its issue back to the queue."""
    return next((why for words, why in END_REASONS if words in reason), "no PR")


def _issue(record: dict[str, object], payload: dict[str, object]) -> int | None:
    for raw in (payload.get("external_id"), payload.get("issue"), record.get("task_id")):
        found = re.search(r"(\d+)$", str(raw or ""))
        if found:
            return int(found.group(1))
    return None


class FlowBook:
    """Every started issue's flow, built one trace record at a time."""

    def __init__(self) -> None:
        """An empty book: no issue started yet, no pull request known."""
        self.flows: dict[int, IssueFlow] = {}
        self.issue_of_pr: dict[str, int] = {}

    def add(self, record: dict[str, object]) -> None:
        """Move the issue the record is about, if it moves one."""
        raw = record.get("payload")
        payload: dict[str, object] = raw if isinstance(raw, dict) else {}
        kind, at = str(record.get("event_type") or ""), str(record.get("occurred_at") or "")
        if kind in PR_MOVES:
            self._pr_move(kind, at, str(payload.get("pr") or ""))
            return
        if kind in PR_CLOSED:
            self._pr_closed(kind, at, str(payload.get("pr") or ""))
            return
        number = _issue(record, payload)
        if number is not None:
            self._issue_event(kind, number, at, {"title": record.get("title"), **payload})

    def _issue_event(self, kind: str, number: int, at: str, payload: dict[str, object]) -> None:
        if kind == "loop.picked":
            self._picked(number, at, str(payload.get("title") or ""))
        elif kind == "delivery.ended":
            self._ended(number, at, payload)
        elif kind == "issue.closed" and number in self.flows:
            self.flows[number].closed = True

    def _picked(self, number: int, at: str, title: str) -> None:
        flow = self.flows.setdefault(number, IssueFlow(number))
        flow.title = title or flow.title
        flow.go(WORK, at)

    def _ended(self, number: int, at: str, payload: dict[str, object]) -> None:
        flow = self.flows.setdefault(number, IssueFlow(number))
        pr, reason = str(payload.get("pr") or ""), str(payload.get("reason") or "")
        if pr:
            self.issue_of_pr[pr] = number
        if pr and "opened a pull request" in reason:
            flow.go(CHECKS, at)
        else:
            flow.go(QUEUE, at, end_reason(reason))

    def _pr_move(self, kind: str, at: str, pr: str) -> None:
        number = self.issue_of_pr.get(pr)
        if number is not None:
            step, why = PR_MOVES[kind]
            self.flows[number].go(step, at, why)

    def _pr_closed(self, kind: str, at: str, pr: str) -> None:
        """Back to the queue, unless a lane already works on the issue again."""
        flow = self.flows.get(self.issue_of_pr.get(pr, 0))
        if flow is not None and flow.step in {CHECKS, MERGE}:
            flow.go(QUEUE, at, PR_CLOSED[kind])

    def started(self, now: datetime) -> list[IssueFlow]:
        """The started issues not yet in main, or in main for under an hour, the earliest step first."""
        shown = [f for f in self.flows.values() if _still_followed(f, now)]
        return sorted(shown, key=lambda f: (STEPS.index(f.step), f.since))


def _still_followed(flow: IssueFlow, now: datetime) -> bool:
    try:
        moved = datetime.fromisoformat(flow.since)
    except ValueError:
        return False
    if flow.step == MAIN:
        return now - moved < DONE_AFTER
    return not flow.closed and now - moved < QUIET_AFTER


def wanted(line: bytes) -> bool:
    """True for a trace line that may move an issue, told before parsing it."""
    start = line.find(KIND_KEY)
    if start < 0:
        return False
    start += len(KIND_KEY)
    return line[start : line.find(b'"', start)] in WANTED


def book_of(dated: list[unrecorded.Dated]) -> FlowBook:
    """The flows of these records, with the pull request ends the trace never wrote (issue #3376)."""
    dated.sort(key=itemgetter(0))
    ends = [(at, {**end, "occurred_at": at.isoformat()}) for at, end in unrecorded.unrecorded_ends(dated)]
    book = FlowBook()
    for _at, record in sorted([*dated, *ends], key=itemgetter(0)):
        book.add(record)
    return book


class FlowReader:
    """Reads the trace from its start once, then only the lines added since the last read."""

    def __init__(self, path: Path) -> None:
        """A reader of the trace at ``path`` that has read nothing yet."""
        self.path = path
        self.book = FlowBook()
        self.dated: list[unrecorded.Dated] = []
        self.offset = 0

    def read(self, now: datetime) -> list[IssueFlow]:
        """Every started issue still followed at ``now``, after reading the new lines."""
        try:
            size = self.path.stat().st_size
        except OSError:
            return self.book.started(now)
        if size < self.offset:  # the trace was replaced: read it again from the start
            self.book, self.dated, self.offset = FlowBook(), [], 0
        found = [record for line in self._new_lines(size) if (record := dated_record(line))]
        if found:
            self.dated.extend(found)
            self.book = book_of(self.dated)
        return self.book.started(now)

    def _new_lines(self, size: int) -> list[bytes]:
        with self.path.open("rb") as handle:
            handle.seek(self.offset)
            lines = handle.read(size - self.offset).split(b"\n")
        self.offset = size - len(lines[-1])  # a line not yet whole is read next time
        return lines[:-1]


def dated_record(line: bytes) -> unrecorded.Dated | None:
    """The record on a trace line that may move an issue, with its time; None for any other line."""
    if not wanted(line):
        return None
    try:
        record = json.loads(line)
        at = datetime.fromisoformat(str(record["occurred_at"]))
    except ValueError, KeyError, TypeError:
        return None
    return (at if at.tzinfo else at.replace(tzinfo=UTC)), record
