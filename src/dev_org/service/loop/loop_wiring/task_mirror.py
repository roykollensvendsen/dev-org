"""Save each open issue of a look as a backlog task in the store (issue #4477).

Step 2 of the own-backlog plan (epic #4283, docs/design/own-backlog.md): the
store holds whole tasks, filled from GitHub at each look while GitHub still
decides. This step turns a look's open issues into stored ``BacklogTask``
records through ``dev_org.foundation.archive.backlog.fill``; the store keeps one
``BacklogChange`` for each save that changes a task. It came out of the merge
pass, which had grown a fifth job. The caller hands in the store and the sink.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.foundation.archive.backlog.fill import StoredIssue, close_missing
from dev_org.foundation.archive.backlog.fill import fill as fill_backlog
from dev_org.service.hosts.hub_store import UNREACHABLE

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.foundation.state.store import BacklogStore
    from dev_org.model.board.board import BoardIssue

#: What a backlog store raises when it cannot keep a task: the hub's database is
#: out of reach or errs, a record is refused (ValueError) or the store is closed.
_STORE_FAILURES = (*UNREACHABLE, RuntimeError, ValueError)


def loop_backlog_fill(
    store: BacklogStore | None,
    on_event: Callable[[str, dict[str, object]], None],
    open_numbers: Callable[[], frozenset[int]] = frozenset,
) -> Callable[[Sequence[BoardIssue]], None]:
    """The loop's backlog-fill step: keep each look's open issues as whole tasks.

    ``store`` is the caller's backlog store, or None when it cannot be
    reached; ``on_event`` is the loop's event sink. Best-effort: a store that
    cannot be reached, or a save that fails, writes one ``backlog.fill_failed``
    event and never stops the look or changes which issue the loop picks.

    ``open_numbers`` gives the numbers of a complete live read, or none. A
    stored task whose issue is not among them is closed (issue #4615).
    """

    def _keep(issues: Sequence[BoardIssue]) -> None:
        if store is None:
            on_event("backlog.fill_failed", {"reason": "the backlog store is unreachable"})
            return
        stored = [record for record in map(_stored, issues) if record is not None]
        try:
            now = datetime.now(UTC)
            fill_backlog(store, stored, at=now)
            close_missing(store, open_numbers(), at=now)
        except _STORE_FAILURES as error:
            on_event("backlog.fill_failed", {"error": str(error)})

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


__all__ = ["loop_backlog_fill"]
