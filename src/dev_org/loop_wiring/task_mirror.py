"""Save every open issue the loop reads as a whole backlog task (own-backlog step 2, issue #4286).

Each look hands the open issues to a store that keeps them as ``BacklogTask``
records, so the database gets the tasks at each look and step 3 can later read
from it. The store itself keeps one ``BacklogChange`` row for what a save
changed and none when nothing did, so an unchanged issue adds nothing and the
history begins at once. A store that cannot be reached writes one journal
record and the look goes on: picking never waits for the save (ADR-DEV-012,
the loop's best-effort steps). It opens no store and talks to no tracker; the
caller hands in the store and the issues the loop already read.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.state.models import BacklogTask

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.board import BoardIssue
    from dev_org.state.store import BacklogStore

#: The author a task filled from the tracker is recorded under: the tracker made it, not dev-org.
BACKLOG_AUTHOR = "github"


def as_backlog_task(issue: BoardIssue, *, author: str) -> BacklogTask:
    """The issue as a whole backlog task, with a stable own ID and its GitHub number.

    The task's own ID is the issue's number for now, so the same issue is the
    same task at each look and an unchanged issue adds no change row; the
    tracker number is kept alongside, so an old link still resolves
    (docs/design/own-backlog.md, step 7). Labels and dependencies are sorted
    so a reorder never reads as a change.
    """
    number = issue.external_id
    return BacklogTask(
        id=number,
        title=issue.title,
        text=issue.body,
        status="open",
        labels=sorted(issue.labels),
        dependencies=sorted(issue.dependencies),
        author=author,
        tracker_numbers={"github": int(number)} if number.isdigit() else {},
    )


def mirror_look(
    issues: list[BoardIssue],
    *,
    store: BacklogStore,
    by: str,
    at: datetime | None = None,
    on_event: Callable[[str, dict[str, object]], None] | None = None,
) -> list[BoardIssue]:
    """Save each open issue as a backlog task; return the issues unchanged.

    Each task is saved through the store, which adds one change row for what a
    save changed and none when nothing did (issue #4286). A store that cannot
    be reached writes one ``backlog.store_unreachable`` journal record and the
    look goes on, so a quiet loop never stops on a quiet database.
    """
    moment = at or datetime.now(UTC)
    for issue in issues:
        task = as_backlog_task(issue, author=BACKLOG_AUTHOR)
        try:
            store.save_backlog_task(task, by=by, at=moment)
        except Exception as error:  # noqa: BLE001 - an unreachable store never stops the look
            if on_event is not None:
                on_event("backlog.store_unreachable", {"error": str(error)})
            break
    return issues


def mirroring(
    fetch: Callable[[], list[BoardIssue]],
    *,
    store: BacklogStore,
    by: str,
    on_event: Callable[[str, dict[str, object]], None] | None = None,
) -> Callable[[], list[BoardIssue]]:
    """A fetch whose look's issues are saved beside the loop, never before the pick.

    Wraps a board fetch so the pick gets the issues at once and the save to
    the backlog runs on its own thread: picking never waits for the save. One
    save runs at a time; a look made while one still runs leaves it alone.
    """
    busy = threading.Lock()

    def _save(issues: list[BoardIssue]) -> None:
        try:
            mirror_look(issues, store=store, by=by, on_event=on_event)
        finally:
            busy.release()

    def _fetch() -> list[BoardIssue]:
        issues = fetch()
        if busy.acquire(blocking=False):
            threading.Thread(target=_save, args=(list(issues),), name="dev-org-mirror").start()
        return issues

    return _fetch


__all__ = ["BACKLOG_AUTHOR", "as_backlog_task", "mirror_look", "mirroring"]
