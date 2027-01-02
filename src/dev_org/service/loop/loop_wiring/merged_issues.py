"""Read which issues dev-org's merges should have closed, for the stall watch (issue #5683).

The merges come from the loop's trace, and the open issues from the read the
merge pass has already made, so this costs no call to GitHub. A ``pr.merged``
record names an issue only when the pull request's text said it closes one. A
partial pull request says its issue stays open, so it is left out here.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.service.loop.loop_wiring.trace_lines import TraceLines

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

_LOG = logging.getLogger(__name__)

_MERGED = "pr.merged"
_ENDED = "delivery.ended"
#: What a line of either record holds, so no other line of the long trace is parsed.
_MARKS = (f'"{_MERGED}"'.encode(), f'"{_ENDED}"'.encode())

#: Who a merge record names when a person merged the pull request (GIT-R23).
_BY_HAND = "operator"
#: The rule of a merge by hand, whose ``by`` is the operator's login.
_BY_HAND_RULE = "by_hand"


@dataclass(frozen=True)
class Merge:
    """The newest merge that should have closed one issue."""

    pr: str
    by: str
    merged_at: str


class MergedIssues:
    """Each issue a merge in the trace should have closed, with its newest merge."""

    def __init__(self, path: Path) -> None:
        """Nothing read yet; the first :meth:`rows` goes through the whole trace once."""
        self._lines = TraceLines(path)
        self._merges: dict[str, Merge] = {}
        self._delivered: set[str] = set()
        #: The newest merge of any pull request the trace holds, for the stuck sign (issue #6821).
        self.newest: datetime | None = None

    def rows(self, open_issues: Mapping[str, str] | None) -> list[dict[str, object]] | None:
        """Each merge as the watch reads it; None when the trace or the open issues are unread.

        ``open_issues`` holds each open issue's number, and when it was reopened.
        """
        try:
            for line in self._lines.new():
                if any(mark in line for mark in _MARKS):
                    self._take(line)
        except OSError as error:
            _LOG.warning("the merges cannot be read for the stall watch: %s", error)
            return None
        if open_issues is None:
            return None
        return [self._row(issue, merge, open_issues) for issue, merge in self._merges.items()]

    def _row(self, issue: str, merge: Merge, open_issues: Mapping[str, str]) -> dict[str, object]:
        """One merge with its issue's state, and whether the pull request was dev-org's own.

        The merge gate arms only dev-org's own pull requests. One merged by hand
        is its own when a delivery in the trace ended with it.
        """
        return {
            "issue": issue,
            "issue_state": "open" if issue in open_issues else "closed",
            "reopened_at": open_issues.get(issue, ""),
            "pr": merge.pr,
            "own": merge.by != _BY_HAND or merge.pr in self._delivered,
            "merged_at": merge.merged_at,
        }

    def _take(self, line: bytes) -> None:
        """Note the merge or the delivery's pull request one trace line holds, if any."""
        try:
            record = json.loads(line)
            kind, payload = record["event_type"], record["payload"]
            pr, issue = str(payload.get("pr") or ""), str(payload.get("issue") or "")
            at = datetime.fromisoformat(record["occurred_at"])
        except ValueError, LookupError, TypeError, AttributeError:
            return  # a broken line says nothing about any merge
        moment = at if at.tzinfo else at.replace(tzinfo=UTC)
        if kind == _MERGED:
            self.newest = max(self.newest or moment, moment)
        if kind == _ENDED:
            self._delivered.add(pr)
        elif kind == _MERGED and issue:
            self._merges[issue] = Merge(pr, _merger(payload), moment.isoformat())


def _merger(payload: Mapping[str, object]) -> str:
    """Who merged; a merge by hand reads as the operator, whatever login it names (issue #6557)."""
    if payload.get("rule") == _BY_HAND_RULE:
        return _BY_HAND
    return str(payload.get("by") or "")


__all__ = ["Merge", "MergedIssues"]
