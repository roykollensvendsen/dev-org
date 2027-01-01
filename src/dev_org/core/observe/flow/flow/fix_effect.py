"""Check, a week after a lesson for a cause of loss closed, that the cause went away (issue #4502).

A lesson filed for a cause in ``flow.losses`` carries the marker the daily
session writes (``self_questions.py``). Closing it once its pull request
merged said nothing of whether the stops stopped: one lesson came back 23
times in eight days. :class:`FixEffectWatch` looks :data:`AFTER` after the
close and compares the cause's stops per attempt in the week before with the
week after. When the share has not fallen by half, the lesson is opened again
with both numbers and the fixes that were tried; when it has, a comment says
so; with fewer than :data:`FEWEST` stops before, the comment says it is too few
to tell. Each check is written as one :data:`CHECKED` record, which
:func:`summary` reads for ``dev-org losses --json``. The core knows only the
board contract :class:`ReturnsBoard`; the caller chooses the adapter.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow import losses as flow_losses
from dev_org.core.observe.flow.flow.lesson_returns import LESSON_PRIORITY, ReturnsBoard
from dev_org.core.observe.flow.flow.losses_daily import FIX_CHECKED
from dev_org.core.observe.flow.flow.stale_quality import moment

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    Record = Mapping[str, object]

#: Written once per checked lesson, with its numbers and its verdict.
CHECKED = FIX_CHECKED

#: How long after the close the check waits, and how long each compared week is.
AFTER = timedelta(days=7)

#: How far back closed lessons are looked for; an older one is never checked.
LOOK_BACK = timedelta(days=21)

#: Fewer stops than this before the fix are too few to tell anything by.
FEWEST = 5

#: How many of the latest checks the summary counts.
LAST = 20

#: How often the watch looks for a lesson that is due.
EVERY = timedelta(hours=1)

#: The verdicts, in the words the comment and the summary use.
HELPED, NOT_HELPED, TOO_FEW = "helped", "not-helped", "too-few"

#: The attempt a share of stops is set against.
ATTEMPT = "loop.picked"

#: The closes that were no fix, so nothing is checked.
_NO_FIX = ("duplicate", "not_planned")

_MARKER = re.compile(r"<!-- dev-org:self-questions cause=([\w-]+):([0-9a-f]{12}) -->")


def digest(cause: str) -> str:
    """The short hash of a cause's shape, as the daily session's marker names it."""
    return hashlib.sha256(cause.encode()).hexdigest()[:12]


def marked_cause(body: str) -> tuple[str, str] | None:
    """The kind and cause hash a lesson's marker names; None for an issue filed for no cause."""
    match = _MARKER.search(body)
    return (match.group(1), match.group(2)) if match else None


@dataclass(frozen=True)
class Period:
    """One week's stops from a cause, and the attempts made in it."""

    stops: int
    attempts: int

    @property
    def share(self) -> float:
        """Stops per attempt; a week without attempts counts its stops alone."""
        return self.stops / self.attempts if self.attempts else float(self.stops)

    def words(self) -> str:
        """The week as a reader sees it."""
        return f"{self.stops} stops in {self.attempts} attempts ({self.share:.0%})"


@dataclass(frozen=True)
class Effect:
    """What one fix did to its cause: the week before the close, and the week after."""

    issue: str
    kind: str
    cause: str
    closed_at: datetime
    before: Period
    after: Period

    @property
    def verdict(self) -> str:
        """:data:`TOO_FEW` with too few stops before; else whether the share fell by half."""
        if self.before.stops < FEWEST:
            return TOO_FEW
        return HELPED if self.after.share <= self.before.share / 2 else NOT_HELPED

    def as_dict(self) -> dict[str, object]:
        """The check as plain JSON, as :data:`CHECKED` holds it."""
        return {
            "issue": self.issue,
            "kind": self.kind,
            "cause": self.cause,
            "closed_at": self.closed_at.astimezone(UTC).isoformat(),
            "before": {"stops": self.before.stops, "attempts": self.before.attempts},
            "after": {"stops": self.after.stops, "attempts": self.after.attempts},
            "verdict": self.verdict,
        }


def _of_cause(stop: flow_losses.Stop, kind: str, cause: str) -> bool:
    return stop.kind == kind and digest(flow_losses.shape(stop.message)) == cause


def _period(stops: Sequence[datetime], attempts: Sequence[datetime], start: datetime) -> Period:
    end = start + AFTER
    return Period(sum(start <= at < end for at in stops), sum(start <= at < end for at in attempts))


def effect(records: Sequence[Record], issue: str, marked: tuple[str, str], closed_at: datetime) -> Effect:
    """The cause's stops and the attempts in the week before ``closed_at`` and the week after."""
    kind, cause = marked
    found = flow_losses.read_stops(records, closed_at + AFTER)
    stops = [stop.at for stop in found if _of_cause(stop, kind, cause)]
    picked = (moment(r.get("occurred_at")) for r in records if r.get("event_type") == ATTEMPT)
    attempts = [at for at in picked if at is not None]
    before = _period(stops, attempts, closed_at - AFTER)
    return Effect(issue, kind, cause, closed_at, before, _period(stops, attempts, closed_at))


def comment(found: Effect, tried: Sequence[str]) -> str:
    """The words the lesson gets: both weeks, the verdict, and what was tried when it did not help."""
    numbers = f"Week before the close: {found.before.words()}. Week after: {found.after.words()}."
    if found.verdict == TOO_FEW:
        return f"Too few to tell whether the fix helped: fewer than {FEWEST} stops before. {numbers}"
    if found.verdict == HELPED:
        return f"The fix helped: the share of stops from this cause fell by at least half. {numbers}"
    listed = "\n".join(f"- {fix}" for fix in tried) or "- No merged pull request is linked to this issue."
    return (
        "The fix did not help: the share of stops from this cause did not fall by half, "
        f"so the issue is open again. {numbers}\n\nWhat was tried:\n\n{listed}\n"
    )


def checked_issues(records: Sequence[Record]) -> set[str]:
    """The lessons a :data:`CHECKED` record already covers."""
    payloads = (r.get("payload") for r in records if r.get("event_type") == CHECKED)
    return {str(p.get("issue")) for p in payloads if isinstance(p, dict)}


def summary(records: Sequence[Record]) -> dict[str, object]:
    """Each fixed cause's latest numbers, and how many of the last :data:`LAST` fixes helped."""
    checks = [r.get("payload") for r in records if r.get("event_type") == CHECKED]
    found = [p for p in checks if isinstance(p, dict)]
    latest = {f"{p.get('kind')}:{p.get('cause')}": p for p in found}
    last = found[-LAST:]
    return {
        "fixes": list(latest.values()),
        "last": len(last),
        "helped": sum(p.get("verdict") == HELPED for p in last),
        "too_few": sum(p.get("verdict") == TOO_FEW for p in last),
    }


@dataclass(frozen=True)
class _Due:
    issue: str
    marked: tuple[str, str]
    closed_at: datetime


def _due(issue: Mapping[str, object], now: datetime, done: set[str]) -> _Due | None:
    """The lesson as a check that is due now, or None."""
    marked = marked_cause(str(issue.get("body") or ""))
    closed_at = moment(issue.get("closed_at"))
    number = str(issue.get("number"))
    if marked is None or closed_at is None or number in done or issue.get("state_reason") in _NO_FIX:
        return None
    return _Due(number, marked, closed_at) if closed_at + AFTER <= now else None


class FixEffectWatch:
    """Each hour: check every lesson for a cause that closed a week ago and is not yet checked."""

    def __init__(
        self,
        read: Callable[[], Sequence[Record]],
        board: Callable[[], object],
        emit: Callable[[str, dict[str, object]], None],
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Bind the watch to the trace, the board, the event sink and the clock."""
        self._read = read
        self._board = board
        self._emit = emit
        self._now = now
        self._due = now()
        self._done: set[str] = set()

    def step(self) -> bool:
        """Check the lessons that are due; say whether any was checked."""
        now = self._now()
        if now < self._due:
            return False
        self._due = now + EVERY
        board = self._board()
        if not isinstance(board, ReturnsBoard):
            return False
        closed = board.closed_issues_labelled(LESSON_PRIORITY, now - LOOK_BACK)
        records: Sequence[Record] | None = None
        acted = False
        for issue in closed:
            records = self._read() if records is None else records
            due = _due(issue, now, self._done | checked_issues(records))
            if due is not None:
                self._check(board, records, due)
                acted = True
        return acted

    def _check(self, board: ReturnsBoard, records: Sequence[Record], due: _Due) -> None:
        """Comment on the lesson, open it again when the fix did not help, and record the check."""
        found = effect(records, due.issue, due.marked, due.closed_at)
        helped = found.verdict != NOT_HELPED
        tried = [] if helped else board.closing_pulls(due.issue)
        board.add_issue_comment(due.issue, comment(found, tried))
        if not helped:
            board.update_issue(due.issue, {"state": "open"})
        self._done.add(due.issue)
        self._emit(CHECKED, found.as_dict())


__all__ = [
    "AFTER",
    "CHECKED",
    "FEWEST",
    "HELPED",
    "LAST",
    "NOT_HELPED",
    "TOO_FEW",
    "Effect",
    "FixEffectWatch",
    "Period",
    "checked_issues",
    "comment",
    "digest",
    "effect",
    "marked_cause",
    "summary",
]
