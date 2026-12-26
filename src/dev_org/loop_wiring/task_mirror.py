"""The loop's own copy of the open issues: each look saves them as backlog tasks (issue #4477).

Step 2 of ``docs/design/own-backlog.md``: GitHub still decides, and dev-org's
store follows it. The caller hands in the store and the loop's event sink;
``dev_org.backlog.fill`` says what a stored task holds. The save runs beside
the look, so a slow or lost database never delays the pick.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.backlog.fill import StoredIssue
from dev_org.backlog.fill import fill as fill_backlog
from dev_org.hub_store import UNREACHABLE

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.core.board import BoardIssue
    from dev_org.state.store import BacklogStore

    type Step = Callable[[Sequence[BoardIssue]], None]

#: The name of the thread that saves a look's issues.
THREAD_NAME = "dev-org-task-mirror"

#: What a backlog store raises when it cannot keep a task: the hub's database is
#: out of reach or errs, a record is refused (ValueError) or the store is closed.
_STORE_FAILURES = (*UNREACHABLE, RuntimeError, ValueError)


def loop_backlog_fill(
    store: BacklogStore | None,
    on_event: Callable[[str, dict[str, object]], None],
    then: Step | None = None,
) -> Step:
    """The loop's backlog-fill step: keep each look's open issues as whole tasks.

    Step 2 of the own-backlog plan (epic #4283, docs/design/own-backlog.md):
    the store holds whole tasks, filled from GitHub at each look while GitHub
    still decides. This step turns the open issues of a look into stored
    ``BacklogTask`` records, so the store is never empty and a change on
    GitHub becomes one kept change (issue #4286). ``store`` is the caller's
    backlog store, or None when it cannot be reached; ``on_event`` is the
    loop's event sink. Best-effort: a store that cannot be reached, or a save
    that fails, writes one ``backlog.fill_failed`` event and never stops the
    look or changes which issue the loop picks (issue #4439, criterion 3).
    ``then`` gets the same issues once they are saved, and is left out when
    the save failed, so a lost store writes one record and not two.
    """

    def _keep(issues: Sequence[BoardIssue]) -> None:
        if store is None:
            on_event("backlog.fill_failed", {"reason": "the backlog store is unreachable"})
            return
        stored: list[StoredIssue] = []
        for issue in issues:
            record = _stored(issue)
            if record is not None:
                stored.append(record)
        try:
            fill_backlog(store, stored, at=datetime.now(UTC))
        except _STORE_FAILURES as error:
            on_event("backlog.fill_failed", {"error": str(error)})
            return
        if then is not None:
            then(issues)

    return _keep


def _stored(issue: BoardIssue) -> StoredIssue | None:
    """One open issue as the backlog fill stores it, or None for one that is no task.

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


def beside_the_look(step: Step) -> Step:
    """Run ``step`` on its own thread, one at a time, so the look never waits for it.

    A look made while a save still runs leaves it alone, and the next look
    saves what changed. The thread is not a daemon, so a single look still
    saves its issues before the program ends.
    """
    busy = threading.Lock()

    def _run(issues: Sequence[BoardIssue]) -> None:
        try:
            step(issues)
        finally:
            busy.release()

    def _start(issues: Sequence[BoardIssue]) -> None:
        if busy.acquire(blocking=False):
            threading.Thread(target=_run, args=(list(issues),), name=THREAD_NAME).start()

    return _start
