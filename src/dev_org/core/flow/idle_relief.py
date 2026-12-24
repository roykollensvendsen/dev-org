"""Release the rework of a sent-back pull request that only a pending split holds (issue #3620).

On 23 December PR #3345 and PR #3358 were sent back for rework while their
issues waited for a split, so the pick skipped both for eleven hours (issue
#3541). This rule is the flow watch's second relief: once such an issue has
waited a whole idle spell, the loop sees it without the split, the next free
lane reworks the open pull request, and the split waits until after it. The
board itself is not changed, and :meth:`ReworkRelief.undo` takes a release back.
An issue held for any other reason, a ``needs:human`` label or a check the
send-back still waits on, is left alone and writes nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.board import slice_reasons
from dev_org.core.labels import NEEDS_SPLIT_LABEL
from dev_org.core.released_split import for_rework

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from dev_org.core.board import BoardIssue

#: The rule named in each ``flow.relieved`` record this relief writes.
RULE = "sent_back_waits_on_split"
#: The skip reason the release lifts, in the slice list's words.
LIFTED = "it must be split first"
#: How long a sent-back issue waits on a split before the watch counts it an idle spell.
IDLE_AFTER = timedelta(minutes=15)
#: The withheld reason of a send-back released before and still waiting for a push.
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

    def __call__(
        self, issues: list[BoardIssue], retry: object, emit: Callable[[str, dict[str, object]], None]
    ) -> list[BoardIssue]:
        """The look's issues, with each sent-back issue a split alone held through an idle spell released."""
        prs = sent_back_prs(retry)
        waiting = {
            issue.external_id
            for issue in issues
            if issue.external_id in prs
            and not _withheld_elsewhere(retry, issue.external_id)
            and held_only_by_split(issue, issues)
        }
        self._forget_all_but(waiting)
        return [
            self._released(issue, prs, emit) if issue.external_id in waiting else issue for issue in issues
        ]

    def undo(self, external_id: str) -> None:
        """Take a release back: the issue waits for its split again, and is not released again."""
        self.relieved.discard(external_id)
        self.since.pop(external_id, None)
        self.undone.add(external_id)

    def _forget_all_but(self, waiting: set[str]) -> None:
        """Drop what the relief remembers of an issue no longer held only by its split."""
        for key in set(self.since) - waiting:
            self.since.pop(key)
            self.relieved.discard(key)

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
            if now - first < self.idle_after:
                return issue
            self.relieved.add(key)
            minutes = int((now - first).total_seconds() // 60)
            payload = {
                "rule": RULE,
                "pr": prs[key],
                "issue": key,
                "lifted": LIFTED,
                "waited_minutes": minutes,
            }
            emit("flow.relieved", payload)
        return replace(
            for_rework(issue), has_open_pr=False, has_ready_pr=False, has_branch=False, continues_own_pr=True
        )


__all__ = ["IDLE_AFTER", "LIFTED", "RULE", "ReworkRelief", "held_only_by_split", "sent_back_prs"]
