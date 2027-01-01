"""Release the rework of a sent-back pull request that only a pending split holds (issue #3620).

On 23 December PR #3345 and PR #3358 were sent back for rework while their
issues waited for a split, so the pick skipped both for eleven hours (issue
#3541). This rule is the flow watch's second relief: once such an issue has
waited a whole idle spell, the loop sees it without the split, the next free
lane reworks the open pull request, and the split waits until after it. The
board itself is not changed, and :meth:`ReworkRelief.undo` takes a release back.
Like the idle watch, it acts at the last look inside its limit (issue #4726).
When a released rework's attempt ends without a ready pull request,
:meth:`ReworkRelief.ended` undoes it and writes one ``flow.relief_undone``
(issue #3679), so the split holds the issue again for the rest of the spell.
An issue held for any other reason, a ``needs:human`` label or a check the
send-back still waits on, is left alone and writes nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.last_look import due
from dev_org.core.observe.flow.flow.relief import idle_record, release_rework_record
from dev_org.model.board.board import slice_reasons
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL
from dev_org.model.slices.released_split import for_rework

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping

    from dev_org.model.board.board import BoardIssue

#: The rule named in each ``flow.relieved`` record this relief writes.
RULE = "sent_back_waits_on_split"
#: The skip reason the release lifts, in the slice list's words.
LIFTED = "it must be split first"
#: How long a sent-back issue waits on a split before the watch counts it an idle spell.
IDLE_AFTER = timedelta(minutes=15)
#: The withheld reason of a send-back released before and still waiting for a push.
#: The fields every ``flow.relief_undone`` carries: the issue, the rule, its pull request, the attempt's end.
UNDONE_FIELDS = ("rule", "issue", "pr", "end")
_AWAITS_PUSH = re.compile(r"PR #(\d+)'s review was already sent back")


def sent_back_prs(retry: object) -> dict[str, int]:
    """Each issue's sent-back pull request, read from the loop's sent-back step."""
    found: dict[str, int] = {}
    withheld: Mapping[str, str] = getattr(retry, "withheld", {}) or {}
    for key, why in withheld.items():
        match = _AWAITS_PUSH.match(why)
        if match:
            found[key] = int(match.group(1))
    answered: Mapping[str, object] = getattr(retry, "answered", {}) or {}
    for key, sent in answered.items():
        pr = str(getattr(sent, "pr", ""))
        if pr.isdigit():
            found[key] = int(pr)
    return found


def _ready_pr(result: object) -> bool:
    """Whether an attempt's result is a pull request opened ready, not as a draft."""
    return isinstance(result, dict) and result.get("pr") is not None and not result.get("draft")


def attempt_end(result: object) -> str:
    """The attempt's end in words: its outcome, ``draft`` without one, or ``failed`` without a result."""
    if not isinstance(result, dict):
        return "failed"
    return str(result.get("outcome") or "draft")


def check_undone(payload: Mapping[str, object]) -> None:
    """Refuse a ``flow.relief_undone`` payload without one of its fields."""
    missing = [name for name in UNDONE_FIELDS if name not in payload]
    if missing:
        message = f"flow.relief_undone payload is missing field(s): {', '.join(missing)}"
        raise ValueError(message)


def held_only_by_split(issue: BoardIssue, issues: list[BoardIssue]) -> bool:
    """Whether the pending split is the one thing that keeps this issue's rework out of the pick."""
    if NEEDS_SPLIT_LABEL not in issue.labels:
        return False
    freed = replace(for_rework(issue), has_open_pr=False, has_ready_pr=False, has_branch=False)
    return not slice_reasons(freed, issues)


def _withheld_elsewhere(retry: object, key: str) -> bool:
    """Whether the sent-back step holds the issue for a reason other than an awaited push."""
    withheld: Mapping[str, str] = getattr(retry, "withheld", {}) or {}
    why = withheld.get(key)
    return why is not None and _AWAITS_PUSH.match(why) is None


@dataclass
class ReworkRelief:
    """The flow watch's rework relief: lifts a split from a sent-back issue's pick, once per spell."""

    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    idle_after: timedelta = IDLE_AFTER
    #: When each sent-back issue was first seen waiting only on its split.
    since: dict[str, datetime] = field(default_factory=dict)
    #: The issues released now; each wrote its one ``flow.relieved``.
    relieved: set[str] = field(default_factory=set)
    #: The releases taken back; they are not released again this run.
    undone: set[str] = field(default_factory=set)
    #: Whether this spell's one ``flow.idle`` has already named its waiting reworks.
    _spell_named: bool = False
    #: When the last look came, and how long before this one, as the idle watch keeps them.
    _last_look: datetime | None = None
    _gap: timedelta = timedelta(0)

    def __call__(
        self,
        issues: list[BoardIssue],
        retry: object,
        emit: Callable[[str, dict[str, object]], None],
        running: Collection[str] = (),
    ) -> list[BoardIssue]:
        """The look's issues, with each sent-back issue a split alone held through an idle spell released.

        An issue in ``running`` already has its rework under way and is left alone (issue #4002).
        """
        self._look()
        prs = sent_back_prs(retry)
        waiting = {
            issue.external_id
            for issue in issues
            if issue.external_id in prs
            and issue.external_id not in running
            and not _withheld_elsewhere(retry, issue.external_id)
            and held_only_by_split(issue, issues)
        }
        self._forget_all_but(waiting)
        self._name_spell(waiting, prs, emit)
        return [
            self._released(issue, prs, emit) if issue.external_id in waiting else issue for issue in issues
        ]

    def _look(self) -> None:
        """Note this look's time, so the gap since the last one tells how late the next would come."""
        now = self.clock()
        self._gap = timedelta(0) if self._last_look is None else now - self._last_look
        self._last_look = now

    def _reached(self, waited: timedelta) -> bool:
        """Whether this look is the last inside the limit, by the idle watch's own rule (issue #4726)."""
        return due(waited.total_seconds(), self._gap.total_seconds(), self.idle_after.total_seconds())

    def _name_spell(
        self, waiting: set[str], prs: Mapping[str, int], emit: Callable[[str, dict[str, object]], None]
    ) -> None:
        """Write the spell's one ``flow.idle`` naming every held rework, when the first is due."""
        now = self.clock()
        if not waiting or self._spell_named:
            return
        first = min(self.since.get(key, now) for key in waiting)
        if not self._reached(now - first):
            return
        self._spell_named = True
        order = sorted(waiting)
        emit("flow.idle", idle_record(order, prs, now - first))

    def undo(self, external_id: str) -> None:
        """Take a release back: the issue waits for its split again, and is not released again."""
        self.relieved.discard(external_id)
        self.since.pop(external_id, None)
        self.undone.add(external_id)

    def ended(self, external_id: str, result: object, emit: Callable[[str, dict[str, object]], None]) -> None:
        """Take back a released rework whose attempt ended without a ready pull request (issue #3679)."""
        if external_id not in self.relieved or _ready_pr(result):
            return
        self.undo(external_id)
        pr = result.get("pr") if isinstance(result, dict) else None
        emit("flow.relief_undone", {"rule": RULE, "issue": external_id, "pr": pr, "end": attempt_end(result)})

    def _forget_all_but(self, waiting: set[str]) -> None:
        """Drop what the relief remembers of an issue no longer held only by its split; its spell is over."""
        for key in set(self.since) - waiting:
            self.since.pop(key)
            self.relieved.discard(key)
        self.undone &= waiting
        if not waiting:
            self._spell_named = False

    def _released(
        self, issue: BoardIssue, prs: Mapping[str, int], emit: Callable[[str, dict[str, object]], None]
    ) -> BoardIssue:
        """The issue as the pick sees it: without its split once it waited a whole idle spell."""
        key = issue.external_id
        if key in self.undone:
            return issue
        now = self.clock()
        first = self.since.setdefault(key, now)
        if key not in self.relieved:
            if not self._reached(now - first):
                return issue
            self.relieved.add(key)
            minutes = int((now - first).total_seconds() // 60)
            payload = release_rework_record(
                rule=RULE, pr=prs[key], issue=key, lifted=LIFTED, waited_minutes=minutes
            )
            emit("flow.relieved", payload)
        return replace(
            for_rework(issue), has_open_pr=False, has_ready_pr=False, has_branch=False, continues_own_pr=True
        )


__all__ = [
    "IDLE_AFTER",
    "LIFTED",
    "RULE",
    "UNDONE_FIELDS",
    "ReworkRelief",
    "attempt_end",
    "check_undone",
    "held_only_by_split",
    "sent_back_prs",
]
