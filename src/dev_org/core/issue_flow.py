"""Each started issue's way through the flow to main, read from the trace (issue #1824).

The owner follows every started issue until its work is in main. This module
folds the loop's trace records, over the trace's whole history, into one flow
per issue with five steps: queued, working, checks, merge queue and main. A
visit to a step is counted by the move into it, so the visits at a step always
equal the moves into it, the issue's first arrival in the queue included. A
move back carries the reason it went back.

It is the reader the approved demo's ``docs/design/tui-demo/flow_build.py``
was, made incremental: :meth:`IssueFlows.add` takes one record at a time, so a
caller that tails the trace feeds it only the lines appended since. It reads
plain records and knows no store, loop or gateway (ADR-DEV-012).
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

Record = dict[str, object]

STEPS = ("queued", "working", "checks", "merge queue", "main")
#: The record types the flow is built from; a tail may skip every other line.
EVENTS = (
    "loop.picked",
    "delivery.ended",
    "delivery.waiting_on_ci",
    "delivery.ready_on_ci",
    "merge.armed",
    "merge.waits_for_likeness",
    "merge.conflict_returned",
    "ci.red_swept",
    "pr.merged",
)
#: Where a pull request's record moves its issue to, and why when that is a move back.
_PR_STEP = {
    "delivery.waiting_on_ci": ("checks", ""),
    "delivery.ready_on_ci": ("checks", ""),
    "merge.conflict_returned": ("checks", "conflict with main"),
    "ci.red_swept": ("queued", "checks failed"),
    "pr.merged": ("main", ""),
    "merge.armed": ("merge queue", ""),
    "merge.waits_for_likeness": ("merge queue", ""),
}
#: A row stays this long after its work reached main, then it is done.
DONE_AFTER = timedelta(hours=1)
#: An issue with no move for this long is no longer followed: closed or left.
FORGET_AFTER = timedelta(hours=24)
_TASK = re.compile(r"t-GH-(\d+)")
_NAMED = re.compile(r"(?:GH-|#)?(\d+)")


@dataclass(frozen=True)
class Move:
    """A move into a step: from where (None for the first arrival), how often, and why."""

    source: str | None
    target: str
    why: str
    times: int

    @property
    def back(self) -> bool:
        """True for a move to the same step or one before it: something went wrong."""
        return self.source is not None and STEPS.index(self.target) <= STEPS.index(self.source)


@dataclass(frozen=True)
class Flow:
    """One issue's way through the flow: where it is, since when, and every move it made."""

    issue: int
    title: str
    step: str
    since: datetime
    moves: tuple[Move, ...]
    visits: dict[str, int] = field(default_factory=dict)

    @property
    def tries(self) -> int:
        """How often a lane worked on it."""
        return self.visits.get("working", 0)

    @property
    def backs(self) -> tuple[Move, ...]:
        """The moves back, the most frequent first."""
        return tuple(sorted((m for m in self.moves if m.back), key=lambda m: -m.times))

    def moves_into(self, step: str) -> int:
        """How many moves came into ``step``; always its visits."""
        return sum(m.times for m in self.moves if m.target == step)


def back_reason(reason: str) -> str:
    """A delivery's end message, cut to the few words the flow shows on its arrow back."""
    words = {
        "draft": "out of time",
        "No commits between": "nothing new",
        "pr-body check": "PR text refused",
        "conflict": "conflict with main",
    }
    return next((short for key, short in words.items() if key in reason), "no PR")


def _moment(record: Record) -> datetime | None:
    raw = record.get("occurred_at")
    if not isinstance(raw, str):
        return None
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _issue(record: Record) -> int | None:
    """The issue a record names: its ``t-GH-N`` task id, else its payload's ``GH-N`` or ``N``."""
    found = _TASK.fullmatch(str(record.get("task_id") or ""))
    if found:
        return int(found.group(1))
    raw = record.get("payload")
    payload: dict[str, object] = raw if isinstance(raw, dict) else {}
    named = _NAMED.fullmatch(str(payload.get("external_id") or payload.get("issue") or ""))
    return int(named.group(1)) if named else None


def _pr(payload: dict[str, object]) -> str:
    return str(payload.get("pr") or "")


def _is_draft(payload: dict[str, object]) -> bool:
    return str(payload.get("draft")).lower() == "true"


def _again(source: str, target: str) -> str:
    """Why an issue went back when no record said: what moving there again means."""
    if source == "main":
        return "next part"
    if target == "checks":
        return "updated, checked again"
    return "draft continued" if target == "working" else "picked again"


class IssueFlows:
    """Every issue's moves, folded from trace records one at a time."""

    def __init__(self) -> None:
        """Start with no records read."""
        self._seq: dict[int, list[tuple[datetime, str, str]]] = defaultdict(list)
        self._titles: dict[int, str] = {}
        self._issue_of_pr: dict[str, int] = {}
        self._waiting: dict[str, list[tuple[datetime, str]]] = defaultdict(list)

    def add_all(self, records: Iterable[Record]) -> IssueFlows:
        """Fold every record in, and give the flows back for a chained call."""
        for record in records:
            self.add(record)
        return self

    def add(self, record: Record) -> None:
        """Fold one record in; a record of no interest is passed over."""
        kind, at = str(record.get("event_type") or ""), _moment(record)
        raw = record.get("payload")
        payload: dict[str, object] = raw if isinstance(raw, dict) else {}
        if at is None or kind not in EVENTS:
            return
        n = _issue(record)
        if kind == "loop.picked" and n is not None:
            self._seq[n].append((at, "working", ""))
            if payload.get("title"):
                self._titles[n] = str(payload["title"])
        elif kind == "delivery.ended" and n is not None:
            self._ended(n, at, payload)
        elif kind in _PR_STEP and _pr(payload):
            if kind == "ci.red_swept" and str(payload.get("issue") or "").isdigit():
                self._link(_pr(payload), int(str(payload["issue"])))
            self._pr_moved(_pr(payload), at, kind)

    def _ended(self, n: int, at: datetime, payload: dict[str, object]) -> None:
        pr = _pr(payload)
        if pr:
            self._link(pr, n)
        if pr and not _is_draft(payload):
            self._seq[n].append((at, "checks", ""))
        else:
            self._seq[n].append((at, "queued", back_reason(str(payload.get("reason") or ""))))

    def _link(self, pr: str, n: int) -> None:
        self._issue_of_pr[pr] = n
        for at, kind in self._waiting.pop(pr, []):
            self._pr_moved(pr, at, kind)

    def _pr_moved(self, pr: str, at: datetime, kind: str) -> None:
        n = self._issue_of_pr.get(pr)
        if n is None:
            self._waiting[pr].append((at, kind))  # its issue is named by a later record
            return
        step, why = _PR_STEP[kind]
        self._seq[n].append((at, step, why))

    def flow(self, n: int) -> Flow | None:
        """The flow of issue ``n``, or None when it was never started."""
        seq = sorted(self._seq.get(n, []))
        if not seq:
            return None
        visits: dict[str, int] = {"queued": 1}
        moves: dict[tuple[str | None, str, str], int] = {(None, "queued", ""): 1}
        prev, since = "queued", seq[0][0]
        for at, step, why in seq:
            if step == prev:
                continue  # still at the same step: a new commit or another look, not a new visit
            visits[step] = visits.get(step, 0) + 1
            back = STEPS.index(step) <= STEPS.index(prev)
            key = (prev, step, (why or _again(prev, step)) if back else "")
            moves[key] = moves.get(key, 0) + 1
            prev, since = step, at
        return Flow(
            issue=n,
            title=self._titles.get(n, ""),
            step=prev,
            since=since,
            moves=tuple(Move(s, t, why, k) for (s, t, why), k in moves.items()),
            visits=visits,
        )

    def started(self, now: datetime) -> list[Flow]:
        """Every started issue not yet done at ``now``, by step from the queue on, the longest there first.

        An issue is done an hour after its work reached main, and no longer
        followed a day after its last move (closed or left without reaching main).
        """
        rows = []
        for n, seq in self._seq.items():
            if not any(step == "working" for _, step, _ in seq):
                continue
            flow = self.flow(n)
            if flow is None:
                continue
            last = max(at for at, _, _ in seq)
            if flow.step == "main" and now - flow.since > DONE_AFTER:
                continue
            if now - last > FORGET_AFTER:
                continue
            rows.append(flow)
        return sorted(rows, key=lambda f: (STEPS.index(f.step), f.since))
