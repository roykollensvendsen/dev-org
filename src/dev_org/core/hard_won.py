"""Tell which merged deliveries had to fight, so only those are asked for a lesson (MOD-R7, issue #5798).

Most merges teach nothing, and one session for each would be about 250 a day.
The lessons come from a delivery that had a red CI run, more than one attempt,
a commit it did not make itself, or a conflict. The first, second and fourth
are read here from the trace's records; the third from the commit messages.

The module reads no file and knows no forge: the caller hands in the records
and the messages.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: The trace event that says a merge was asked for its lesson, and why.
ASKED_EVENT = "learning.asked"

RED_CI = "a CI run was red"
MANY_ATTEMPTS = "it took more than one attempt"
CONFLICT = "a conflict with main was resolved"
FOREIGN_COMMIT = "it holds a commit the delivery did not make"

_OPENED, _ENDED, _MERGED = "pr.opened", "delivery.ended", "pr.merged"

#: What each record of trouble says about the pull request it names.
_TROUBLE = {
    "ci.rerun": RED_CI,
    "ci.failed_again": RED_CI,
    "ci.handback": RED_CI,
    "ci.red_drafted": RED_CI,
    "delivery.ci_red": RED_CI,
    "merge.conflict_returned": CONFLICT,
    "merge.conflict_restarted": CONFLICT,
    "merge.conflict_handed": CONFLICT,
    "merge.conflict_asked": CONFLICT,
    "loop.retry_after_conflict": CONFLICT,
    "delivery.waiting_draft_conflicts": CONFLICT,
}

#: Every event type :class:`HardWonMerges` reads; a caller may leave the others out.
EVENTS = frozenset({_OPENED, _ENDED, _MERGED, ASKED_EVENT, *_TROUBLE})

#: The trailer dev-org writes on each commit a delivery makes, and on no other (GIT-R7).
_ATTEMPT_TRAILER = re.compile(r"^Attempt: \S", re.MULTILINE)


@dataclass(frozen=True)
class DeliveredMerge:
    """One delivery's merged pull request, and the trouble the trace holds about it."""

    issue: str
    pr: str
    merged_at: str
    reasons: tuple[str, ...] = ()


def has_foreign_commit(messages: Iterable[str]) -> bool:
    """Whether any commit lacks the delivery's own trailer, as a hand fix by the supervisor does."""
    return any(not _ATTEMPT_TRAILER.search(message) for message in messages)


def _bare(number: object) -> str:
    return str(number or "").removeprefix("GH-")


class HardWonMerges:
    """The deliveries' merges in a trace, fed one record at a time.

    An issue's trouble is forgotten once its pull request merges, so a second
    delivery of the same issue is judged on its own.
    """

    def __init__(self) -> None:
        """Know of no delivery yet."""
        self._issue_of: dict[str, str] = {}
        self._attempts: dict[str, set[str]] = defaultdict(set)
        self._trouble: dict[str, set[str]] = defaultdict(set)
        self._asked: set[str] = set()
        self._merges: list[DeliveredMerge] = []

    def take(self, record: Mapping[str, object]) -> None:
        """Note what one trace record says about a delivery."""
        kind, payload = record.get("event_type"), record.get("payload")
        if not isinstance(payload, dict):
            return
        pr, issue = _bare(payload.get("pr")), _bare(payload.get("issue"))
        if kind == _OPENED:
            self._issue_of[pr] = issue
        elif kind == _ENDED:
            self._attempts[issue].add(str(payload.get("attempt_id")))
        elif kind == ASKED_EVENT:
            self._asked.add(pr)
        elif kind == _MERGED:
            self._merged(pr, str(record.get("occurred_at") or ""))
        elif kind in _TROUBLE:
            self._trouble[pr].add(_TROUBLE[str(kind)])

    def _merged(self, pr: str, at: str) -> None:
        """Judge one merge, and forget its issue; a pull request no delivery opened is passed over."""
        issue = self._issue_of.get(pr)
        if issue is None:
            return
        tries = [number for number, owner in self._issue_of.items() if owner == issue]
        reasons = {reason for number in tries for reason in self._trouble.pop(number, ())}
        if len(self._attempts.pop(issue, ())) > 1:
            reasons.add(MANY_ATTEMPTS)
        for number in tries:
            del self._issue_of[number]
        self._merges.append(DeliveredMerge(issue, pr, at, tuple(sorted(reasons))))

    def new(self) -> list[DeliveredMerge]:
        """The merges seen since the last call that nobody has asked for a lesson yet."""
        merges, self._merges = self._merges, []
        return [merge for merge in merges if merge.pr not in self._asked]


__all__ = [
    "ASKED_EVENT",
    "CONFLICT",
    "EVENTS",
    "FOREIGN_COMMIT",
    "MANY_ATTEMPTS",
    "RED_CI",
    "DeliveredMerge",
    "HardWonMerges",
    "has_foreign_commit",
]
