"""Read what the stall watch is handed: pull request facts and running attempts (issues #2677, #2682).

GitHub's list of open pull requests says neither whether the checks passed nor
whether a pull request conflicts with main, so the stall watch, whose rules
read both, never named a stuck one. This module reads them through the
gateway's own reads, one pull request at a time, and adds them to the merge
pass's snapshots under the names the watch reads: ``checks``, ``check_runs``,
``conflict``, ``hold`` and ``unfinished_checks``. The merge gates read none of
those names.

A fact that cannot be read is left out, so no rule judges the pull request on
it, and the others are still read. ``checks_unread`` says that the unfinished
checks are such a fact, so a failed read is not taken for checks that finished.
``conflict_unread`` says the same of the conflict (issue #2763).

The watch also names an attempt still recorded as running after its issue was
closed. The attempts are read from the loop's own trace, and each one's issue
state from the board. When either cannot be read the answer is None, never an
empty list, so the watch does not take a failed read for work that has ended.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from http.client import HTTPException
from typing import TYPE_CHECKING, Protocol

from dev_org.core.flow.ready_blocker_relief import RULE, ReadyMarks
from dev_org.core.flow.relief import BlockerRelief
from dev_org.core.labels import NEEDS_HUMAN_LABEL
from dev_org.core.pr_risk import label_names
from dev_org.follow.trace import _DELIVERY_ENDS

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from dev_org.core.board import BoardIssue
    from dev_org.core.flow.ready_blocker_relief import LabelBoard
    from dev_org.gateway.github import GitHubAdapter

_LOG = logging.getLogger(__name__)

#: The conclusions of a check that has finished; any other word means it still runs.
_FINISHED = frozenset(
    {
        "success",
        "neutral",
        "skipped",
        "failure",
        "cancelled",
        "timed_out",
        "action_required",
        "startup_failure",
    }
)

#: GitHub's merge state while it has not yet worked out whether a PR conflicts.
_UNKNOWN = "unknown"


def with_stall_facts(
    snapshots: Sequence[Mapping[str, object]], adapter: GitHubAdapter
) -> list[dict[str, object]]:
    """The snapshots with the checks, conflict and hold the stall watch's rules read.

    GitHub works out a merge state only when asked, and forgets it when main
    moves. A state still unknown is therefore asked for once more, after every
    other pull request has been read.
    """
    states = [_merge_status(snapshot, adapter) for snapshot in snapshots]
    return [
        {
            **snapshot,
            **_facts(snapshot, state if _known(state) else _merge_status(snapshot, adapter), adapter),
        }
        for snapshot, state in zip(snapshots, states, strict=True)
    ]


def _merge_status(snapshot: Mapping[str, object], adapter: GitHubAdapter) -> dict[str, object]:
    """The gateway's merge state and failed required checks; empty when unreadable."""
    with contextlib.suppress(Exception):  # an unread fact is left out, never guessed
        return dict(adapter.pr_merge_status(pr=str(snapshot.get("number") or "")))
    return {}


def _known(status: Mapping[str, object]) -> bool:
    """Whether GitHub has said if the pull request conflicts."""
    return str(status.get("state") or _UNKNOWN) != _UNKNOWN


def _conclusions(snapshot: Mapping[str, object], adapter: GitHubAdapter) -> dict[str, str]:
    """Each check's conclusion on the head commit; empty when unreadable or none has started."""
    head = str(snapshot.get("head_sha") or "")
    if head:
        with contextlib.suppress(Exception):  # an unread fact is left out, never guessed
            return dict(adapter.check_conclusions(sha=head))
    return {}


def _facts(
    snapshot: Mapping[str, object], status: Mapping[str, object], adapter: GitHubAdapter
) -> dict[str, object]:
    """What could be read about one pull request, under the names the watch reads."""
    facts: dict[str, object] = {}
    if NEEDS_HUMAN_LABEL in {name.lower() for name in label_names(snapshot.get("labels"))}:
        facts["hold"] = True
    if _known(status):
        facts["conflict"] = status["state"] == "dirty"
    else:
        facts["conflict_unread"] = True
    facts.update(_unfinished_facts(status))
    if status:
        facts.update(_check_facts(status, _conclusions(snapshot, adapter)))
    return facts


def _unfinished_facts(status: Mapping[str, object]) -> dict[str, object]:
    """The required checks that have not finished, or that they could not be read this pass."""
    names = status.get("unfinished_checks")
    return {"unfinished_checks": names} if isinstance(names, list) else {"checks_unread": True}


def _check_facts(status: Mapping[str, object], conclusions: Mapping[str, str]) -> dict[str, object]:
    """The check verdict and the failed required checks; nothing until every check has finished."""
    if not conclusions or not _FINISHED.issuperset(conclusions.values()):
        return {}
    failed = status.get("failed_checks")
    if isinstance(failed, list) and failed:
        # The gateway judged each check by its newest run; only a cancelled one is told apart,
        # because the watch does not call a cancelled run a failure.
        runs = [
            {"name": name, "conclusion": "cancelled" if conclusions.get(name) == "cancelled" else "failure"}
            for name in failed
        ]
        return {"checks": "FAILURE", "check_runs": runs}
    # Green counts as able to merge, so it is not said while the conflict is unknown.
    return {"checks": "SUCCESS"} if _known(status) else {}


#: How far back an attempt may have started. The trace keeps attempts from
#: weeks ago that never wrote an end; they are lost records, not stalls.
WINDOW = timedelta(hours=24)

_UNREADABLE = (OSError, HTTPException, ValueError, LookupError, TypeError, AttributeError, RuntimeError)


class IssueReader(Protocol):
    """What this module needs of the board: one issue with its ``state``."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue's facts, read from the board."""
        ...


@dataclass(frozen=True)
class Attempt:
    """One attempt as the trace shows it: its issue, its start, and whether it still runs."""

    id: str
    issue: int
    started_at: datetime
    running: bool = True


def _dates(since: datetime, now: datetime) -> tuple[bytes, ...]:
    """Every UTC date a record from ``since`` until just after ``now`` can carry."""
    first = since.astimezone(UTC).date()
    days = (now.astimezone(UTC).date() - first).days + 2
    return tuple(str(first + timedelta(days=n)).encode() for n in range(days))


def _parsed(line: bytes) -> dict[str, object]:
    """The record one trace line holds; empty when it holds none."""
    try:
        record = json.loads(line)
    except ValueError:
        return {}
    return record if isinstance(record, dict) else {}


def _moment(record: dict[str, object]) -> datetime | None:
    """When the record happened, or None when it does not say."""
    try:
        moment = datetime.fromisoformat(str(record.get("occurred_at")))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


class RunningAttempts:
    """The attempts one trace shows as running, read again only where the file grew.

    The trace is well over 100 MB and the merge pass runs every two minutes,
    so each read takes only the lines appended since the last one.
    """

    def __init__(self, path: Path) -> None:
        """Nothing read yet; the first :meth:`read` goes through the whole file once."""
        self.path = path
        self._offset = 0
        self._attempts: dict[str, Attempt] = {}

    def read(self, now: datetime) -> list[Attempt]:
        """The attempts started within the window that have not ended; raises when the trace is unreadable."""
        since = now - WINDOW
        dates = _dates(since, now)
        with self.path.open("rb") as handle:
            if os.fstat(handle.fileno()).st_size < self._offset:  # rotated or cut short
                self._offset, self._attempts = 0, {}
            handle.seek(self._offset)
            for line in handle:
                if not line.endswith(b"\n"):
                    break  # still being written: the next read takes it whole
                self._offset += len(line)
                if any(date in line for date in dates):
                    self._take(_parsed(line))
        self._attempts = {key: a for key, a in self._attempts.items() if a.started_at >= since}
        return [attempt for attempt in self._attempts.values() if attempt.running]

    def _take(self, record: dict[str, object]) -> None:
        """Note the attempt a record names, and end its issue's attempts when the delivery ended."""
        found = re.fullmatch(r"t-GH-(\d+)", str(record.get("task_id") or ""))
        if found is None:
            return
        issue = int(found.group(1))
        self._note(record, issue)
        if record.get("event_type") in _DELIVERY_ENDS:
            for key, attempt in self._attempts.items():
                if attempt.issue == issue:
                    self._attempts[key] = replace(attempt, running=False)

    def _note(self, record: dict[str, object], issue: int) -> None:
        """Remember an attempt from the first record that names it."""
        named, moment = str(record.get("attempt_id") or ""), _moment(record)
        if named and moment:
            self._attempts.setdefault(named, Attempt(named, issue, moment))


def running_lanes(
    attempts: RunningAttempts, board: IssueReader, now: datetime | None = None
) -> list[dict[str, object]] | None:
    """Each running attempt with its issue's state, as the stall watch reads them; None when unreadable."""
    try:
        running = attempts.read(now or datetime.now(UTC))
        states = {issue: _issue_state(board, issue) for issue in {a.issue for a in running}}
    except _UNREADABLE as error:
        _LOG.warning("the running attempts cannot be read for the stall watch: %s", error)
        return None
    return [
        {
            "issue": attempt.issue,
            "attempt": attempt.id,
            "state": "running",
            "issue_state": states[attempt.issue],
            "started_at": attempt.started_at.isoformat(),
        }
        for attempt in running
    ]


def _issue_state(board: IssueReader, issue: int) -> str:
    """The issue's state on the board; an answer without one counts as unreadable."""
    state = str(board.read_issue(str(issue)).get("state") or "")
    if not state:
        msg = f"the board gave no state for issue #{issue}"
        raise ValueError(msg)
    return state


def blocker_relief(
    issues: Callable[[], Sequence[BoardIssue]],
    board: Callable[[], LabelBoard],
    emit: Callable[[str, dict[str, object]], None],
) -> BlockerRelief:
    """The flow watch's relief that marks ready the issue an idle spell waits on most (issue #3810)."""
    return BlockerRelief(marks=ReadyMarks(board=board), issues=issues, emit=emit)


#: The failures of a board read or label write that the relief records rather than raises.
_RELIEF_FAILURES = (OSError, RuntimeError, ValueError, LookupError, TypeError, HTTPException)


def idle_relief(
    issues: Callable[[], Sequence[BoardIssue]], board: Callable[[], LabelBoard]
) -> Callable[[Mapping[str, object], Callable[[str, dict[str, object]], None]], bool]:
    """The board loop's step on ``flow.idle``: one set of marks, so its undo knows every label it added.

    A board that cannot be read or labelled records ``flow.relief_failed``; the loop goes on.
    """
    marks = ReadyMarks(board=board)

    def relieve(spell: Mapping[str, object], emit: Callable[[str, dict[str, object]], None]) -> bool:
        try:
            return BlockerRelief(marks=marks, issues=issues, emit=emit).on_idle(spell)
        except _RELIEF_FAILURES as error:
            _LOG.warning("idle relief failed: %s", error)
            emit("flow.relief_failed", {"rule": RULE, "error": str(error)[:300]})
            return False

    return relieve


__all__ = [
    "WINDOW",
    "Attempt",
    "IssueReader",
    "RunningAttempts",
    "blocker_relief",
    "idle_relief",
    "running_lanes",
    "with_stall_facts",
]
