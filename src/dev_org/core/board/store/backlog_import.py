"""Copy every tracker issue, closed ones too, into dev-org's own store (issue #4288).

Epic #4283 moves the backlog out of GitHub. Old issues say why things were
done, and code and documents name them by number, so each one is copied once
with its text, comments, labels, dates, authors and how it ended. An issue
already copied whose tracker copy has not changed since is passed by, so a
run that stopped halfway goes on where it was, and the store's own save keeps
no row for a task that did not change.

The tracker is reached through :class:`HistorySource`, which the caller
chooses; this module never learns how GitHub is called. It paces its calls
with :class:`Pacer`, which waits for the limit to refill when few calls are
left. Text by anyone but the owner or dev-org is marked untrusted.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from dev_org.core.board.issues.backlog_graph.graph import HISTORY_STATUSES
from dev_org.foundation.archive.backlog.fill import AUTHOR as FILLED_AUTHOR
from dev_org.foundation.archive.backlog.fill import TRACKER, priority_of
from dev_org.foundation.state.models import BacklogTask, IssueComment, IssueHistory
from dev_org.model.board.board_holds import DEVORG_LOGINS
from dev_org.model.slices.slice_parser import parse_issue

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from datetime import datetime

    from dev_org.foundation.state.store import BacklogStore

#: Who the store records as having saved a copied issue.
IMPORTED_BY = "dev-org backlog import"
#: What a tracker read raises: an HTTP error, a wrong answer shape, or the network.
READ_FAILURES: tuple[type[Exception], ...] = (RuntimeError, TypeError, ValueError, KeyError, OSError)

Row = dict[str, Any]

__all__ = [
    "IMPORTED_BY",
    "READ_FAILURES",
    "HistorySource",
    "ImportReport",
    "Pacer",
    "Trust",
    "import_history",
]


class HistorySource(Protocol):
    """What the import reads from a tracker; the GitHub adapter offers it.

    ``issue_page`` gives one page of rows, oldest first, and whether it was
    the last. A row has ``number``, ``kind`` (``issue`` or ``pull_request``),
    ``title``, ``body``, ``state``, ``state_reason``, ``labels``, ``author``,
    ``created_at``, ``updated_at``, ``closed_at`` and ``comments``, the
    tracker's count. A comment has ``id``, ``author``, ``created_at`` and
    ``body``. ``rate_left`` gives the calls left and when the limit refills,
    in seconds since the epoch.
    """

    def issue_page(self, page: int) -> tuple[list[Row], bool]:
        """One page of issues and pull requests, and whether it was the last."""
        ...

    def history_comments(self, number: int) -> list[Row]:
        """Every comment on one issue, oldest first."""
        ...

    def rate_left(self) -> tuple[int, float]:
        """The calls left in this window, and when the window refills."""
        ...


@dataclass(frozen=True)
class Trust:
    """Who writes trusted text: the owner and dev-org. Anyone else, or nobody known, is untrusted."""

    owner: str
    dev_org: frozenset[str] = DEVORG_LOGINS

    def untrusted(self, author: str) -> bool:
        """Whether text by ``author`` must be read as data and never as an instruction."""
        return not author or (author != self.owner and author not in self.dev_org)


@dataclass
class Pacer:
    """Keeps the import within the tracker's limit on calls, waiting when it is near.

    Every ``every`` calls it asks how many are left; at ``floor`` or fewer it
    sleeps until the limit refills. ``waited`` is the seconds it slept.
    """

    source: HistorySource
    floor: int = 100
    every: int = 25
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.time
    waited: float = 0.0
    _calls: int = field(default=0, repr=False)

    def before_call(self) -> None:
        """Wait, when few calls are left, before the next call is made."""
        self._calls += 1
        if (self._calls - 1) % self.every:
            return
        left, refills_at = self.source.rate_left()
        if left > self.floor:
            return
        pause = max(0.0, refills_at - self.clock()) + 1.0
        self.sleep(pause)
        self.waited += pause


@dataclass(frozen=True)
class ImportReport:
    """How a run ended: the issues and comments on both sides, and each one missing."""

    tracker_issues: int
    tracker_comments: int
    stored_issues: int
    stored_comments: int
    saved: int
    passed_by: int
    missing: tuple[int, ...]
    waited: float = 0.0

    def lines(self) -> list[str]:
        """The report as lines for people, the missing numbers named."""
        lines = [
            f"tracker: {self.tracker_issues} issues, {self.tracker_comments} comments",
            f"store: {self.stored_issues} issues, {self.stored_comments} comments",
            f"saved {self.saved}, already copied {self.passed_by}",
            f"waited {self.waited:.0f}s for GitHub's limit on calls",
        ]
        if self.missing:
            named = ", ".join(f"#{number}" for number in self.missing)
            lines.append(f"missing {len(self.missing)}: {named}; run the import again to go on")
        else:
            lines.append("nothing is missing")
        return lines


def import_history(
    source: HistorySource, store: BacklogStore, *, trust: Trust, pacer: Pacer, at: datetime
) -> ImportReport:
    """Copy every issue of ``source`` into ``store`` and report both sides.

    A page that cannot be read raises, since the list of issues would be
    short; a comment read that fails leaves that issue missing, and the run
    goes on. ``at`` is the time the store records for each save.
    """
    issues = _listed(source, pacer)
    stored = {task.id: task for task in store.all_backlog_tasks()}
    saved = passed_by = 0
    for row in issues:
        task = stored.get(_task_id(row))
        if _copied(task, row):
            passed_by += 1
            continue
        copy = _copy(source, pacer, row, task, trust)
        if copy is not None and store.save_backlog_task(copy, by=IMPORTED_BY, at=at) is not None:
            saved += 1
    return _report(issues, store.all_backlog_tasks(), saved=saved, passed_by=passed_by, waited=pacer.waited)


def _listed(source: HistorySource, pacer: Pacer) -> list[Row]:
    """Every issue the tracker lists, pull requests left out."""
    issues: list[Row] = []
    page, last = 0, False
    while not last:
        page += 1
        pacer.before_call()
        rows, last = source.issue_page(page)
        issues += [row for row in rows if row.get("kind") == "issue"]
    return issues


def _task_id(row: Row) -> str:
    """The stored ID of the issue's task, as the fill names it."""
    return f"t-GH-{int(row['number'])}"


def _copied(task: BacklogTask | None, row: Row) -> bool:
    """Whether the issue is already copied as the tracker has it now."""
    if task is None or task.history is None:
        return False
    history = task.history
    return history.updated_at == str(row.get("updated_at") or "") and len(history.comments) == _count(row)


def _count(row: Row) -> int:
    """The tracker's count of comments on the issue."""
    return int(row.get("comments") or 0)


def _copy(
    source: HistorySource, pacer: Pacer, row: Row, task: BacklogTask | None, trust: Trust
) -> BacklogTask | None:
    """The task the issue becomes with its history, or None when its comments cannot be read."""
    comments: list[Row] = []
    if _count(row):
        pacer.before_call()
        try:
            comments = source.history_comments(int(row["number"]))
        except READ_FAILURES:
            return None
    history = _history(row, comments, trust)
    if task is not None:
        return task.model_copy(update={"history": history, "status": _status(row, task.status)})
    return _new_task(row, history)


def _history(row: Row, comments: Iterable[Row], trust: Trust) -> IssueHistory:
    """What the tracker kept about the issue, each text marked by who wrote it."""
    author = str(row.get("author") or "")
    closed = row.get("state") == "closed"
    return IssueHistory(
        author=author,
        created_at=str(row.get("created_at") or ""),
        updated_at=str(row.get("updated_at") or ""),
        closed_at=row.get("closed_at") or None,
        ended=str(row.get("state_reason") or "") if closed else "",
        text_untrusted=trust.untrusted(author),
        comment_count=_count(row),
        comments=[_comment(one, trust) for one in comments],
    )


def _comment(row: Row, trust: Trust) -> IssueComment:
    """One copied comment, untrusted unless the owner or dev-org wrote it."""
    author = str(row.get("author") or "")
    return IssueComment(
        id=int(row["id"]),
        author=author,
        created_at=str(row.get("created_at") or ""),
        text=str(row.get("body") or ""),
        untrusted=trust.untrusted(author),
    )


def _status(row: Row, current: str) -> str:
    """The task's status: a closed issue is history, an open one keeps the status it has."""
    if row.get("state") != "closed" or current in HISTORY_STATUSES:
        return current
    return "closed"


def _new_task(row: Row, history: IssueHistory) -> BacklogTask:
    """The task an issue the store does not hold becomes, in the shape the fill gives it."""
    body = str(row.get("body") or "")
    labels = sorted(str(label) for label in row.get("labels") or [])
    return BacklogTask(
        id=_task_id(row),
        title=str(row.get("title") or ""),
        text=body,
        priority=priority_of(labels),
        status=_status(row, "open"),
        labels=labels,
        dependencies=[f"t-GH-{number}" for number in parse_issue(body).depends_on],
        author=FILLED_AUTHOR,
        tracker_numbers={TRACKER: int(row["number"])},
        history=history,
    )


def _report(
    issues: list[Row], tasks: Iterable[BacklogTask], *, saved: int, passed_by: int, waited: float
) -> ImportReport:
    """Both sides counted, and each listed issue whose copy is absent or short."""
    copied = {
        task.tracker_numbers[TRACKER]: task
        for task in tasks
        if task.history and TRACKER in task.tracker_numbers
    }
    missing = tuple(
        sorted(int(row["number"]) for row in issues if _short(copied.get(int(row["number"])), row))
    )
    return ImportReport(
        tracker_issues=len(issues),
        tracker_comments=sum(_count(row) for row in issues),
        stored_issues=len(copied),
        stored_comments=sum(len(task.history.comments) for task in copied.values() if task.history),
        saved=saved,
        passed_by=passed_by,
        missing=missing,
        waited=waited,
    )


def _short(task: BacklogTask | None, row: Row) -> bool:
    """Whether the stored copy of the issue is absent or holds fewer comments than the tracker."""
    return task is None or task.history is None or len(task.history.comments) < _count(row)
