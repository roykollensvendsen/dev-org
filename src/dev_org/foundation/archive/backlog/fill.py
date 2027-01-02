"""Fill dev-org's stored backlog from the open issues the loop read (issue #4439).

Epic #4283 moves the backlog into dev-org's own store. Step 2 of its plan
(docs/design/own-backlog.md) says the store holds whole tasks, filled from
GitHub at each look while GitHub still decides. This module turns one look's
open issues into stored backlog tasks and saves each with its title, text,
priority, status, labels, dependencies and its number in the tracker, so the
store holds the whole task and keeps one change row for every edit. A stored
task whose issue has left the open ones is closed (issue #4615). It reads
no tracker and no disk itself: the caller hands in the issues and the store,
and the store's own ``save_backlog_task`` records the change (issue #4286).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from dev_org.foundation.state.models import BacklogTask

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping
    from datetime import datetime

    from dev_org.foundation.state.models import BacklogChange
    from dev_org.foundation.state.store import BacklogStore

#: The tracker whose number a stored task remembers; keys ``tracker_numbers``.
TRACKER = "github"
#: The author a task filled from the tracker is attributed to, since the
#: open-issue read the loop makes carries no author (issue #4439).
AUTHOR = "github"
#: The store's one priority level, checked by the model (BOARD-R36).
Priority = Literal["P0", "P1", "P2"]
#: A GitHub ``prio:N`` label's store-level priority (BOARD-R36: 1 is highest).
PRIORITY_LABELS: dict[str, Priority] = {"prio:1": "P0", "prio:2": "P1", "prio:3": "P2"}
#: The store's lowest priority, used when the issue has no ``prio:`` label.
DEFAULT_PRIORITY: Priority = "P2"


@dataclass(frozen=True)
class StoredIssue:
    """One open issue as the fill records it, without a tracker's shape.

    ``number`` is the issue's number in the tracker; ``dependencies`` names
    the tasks it waits on by their stored IDs, ``t-GH-<n>``.
    """

    number: int
    title: str
    text: str = ""
    labels: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    author: str = AUTHOR

    @property
    def id(self) -> str:
        """The task's own ID, ``t-GH-<number>``, matching the loop's event ID."""
        return f"t-GH-{self.number}"


class OpenIssue(Protocol):
    """What an open issue read from the board offers, as the loop's ``BoardIssue`` does."""

    @property
    def external_id(self) -> str:
        """The issue's number in the tracker, with or without a ``GH-`` prefix."""

    @property
    def title(self) -> str:
        """The issue's title."""

    @property
    def body(self) -> str:
        """The issue's text."""

    @property
    def labels(self) -> Collection[str]:
        """The issue's labels, in no order."""

    @property
    def dependencies(self) -> Mapping[str, str]:
        """The issue numbers it waits on, each with its state."""

    @property
    def in_inbox(self) -> bool:
        """Whether it waits in the inbox for the owner's acceptance."""


def stored_issue(issue: OpenIssue) -> StoredIssue | None:
    """One open issue as the fill stores it, or None for one that is no task.

    An issue without a number is none, and neither is one from outside that
    waits in the inbox until the owner accepts it (issue #4607).
    """
    if issue.in_inbox:
        return None
    try:
        number = int(issue.external_id.removeprefix("GH-"))
    except ValueError:
        return None
    return StoredIssue(
        number=number,
        title=issue.title,
        text=issue.body,
        labels=tuple(issue.labels),
        dependencies=tuple(f"t-GH-{dependency}" for dependency in issue.dependencies),
    )


def task_for(issue: StoredIssue) -> BacklogTask:
    """The stored task one open issue becomes, with its tracker number."""
    return BacklogTask(
        id=issue.id,
        title=issue.title,
        text=issue.text,
        priority=priority_of(issue.labels),
        status="open",
        labels=sorted(issue.labels),
        dependencies=list(issue.dependencies),
        author=issue.author,
        tracker_numbers={TRACKER: issue.number},
    )


def fill(
    store: BacklogStore, issues: Iterable[StoredIssue], *, at: datetime, by: str = AUTHOR
) -> list[BacklogChange]:
    """Save each issue as a stored task and return the change each save kept.

    A save that changes nothing keeps no row, so filling the same issues again
    adds no task and no change (criterion 2); only a field that differs adds
    one change row, attributed to the filler ``by``.
    """
    changes: list[BacklogChange] = []
    for issue in issues:
        change = store.save_backlog_task(task_for(issue), by=by, at=at)
        if change is not None:
            changes.append(change)
    return changes


def close_missing(
    store: BacklogStore, open_numbers: Collection[int], *, at: datetime, by: str = AUTHOR
) -> list[BacklogChange]:
    """Close each stored open task whose issue is not in ``open_numbers``; return the kept changes.

    ``open_numbers`` must come from a complete live read of the tracker. No
    numbers at all closes nothing, since an empty answer is more likely a
    fault than a finished board. A task without a tracker number is left alone.
    A reopened issue needs no step of its own: :func:`fill` saves it as open.
    """
    if not open_numbers:
        return []
    changes: list[BacklogChange] = []
    for task in store.all_backlog_tasks():
        number = task.tracker_numbers.get(TRACKER)
        if task.status != "open" or number is None or number in open_numbers:
            continue
        change = store.save_backlog_task(task.model_copy(update={"status": "closed"}), by=by, at=at)
        if change is not None:
            changes.append(change)
    return changes


def priority_of(labels: Iterable[str]) -> Priority:
    """The issue's priority from its one ``prio:N`` label, or the default.

    Two priority labels give the default, as in the comparison with the
    tracker: labels come in no order, so picking one could differ each run.
    """
    levels = [PRIORITY_LABELS[label] for label in labels if label in PRIORITY_LABELS]
    return levels[0] if len(levels) == 1 else DEFAULT_PRIORITY


__all__ = [
    "AUTHOR",
    "DEFAULT_PRIORITY",
    "PRIORITY_LABELS",
    "TRACKER",
    "OpenIssue",
    "StoredIssue",
    "close_missing",
    "fill",
    "priority_of",
    "stored_issue",
    "task_for",
]
