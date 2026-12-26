"""Save each open issue the loop read as a whole task, one change row per change (epic #4283).

Step 2 of docs/design/own-backlog.md: the database holds the whole tasks,
filled from GitHub at each look, and GitHub still decides. This is the loop's
board-keeping step: given the open issues of a look it saves each as a whole
task, and each save that changes a task keeps one ``BacklogChange`` record
saying who changed what and when, so the history begins at once. A store that
cannot be reached is journaled once and the look goes on; picking never waits
for the save (the mirror is best-effort and never raises into the loop). It
never imports the service: the store and the journal sink are handed in by
the caller, and the choice of adapter is the caller's (ADR-DEV-012).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.state.models import BacklogTask

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.board import BoardIssue
    from dev_org.state.store import BacklogStore

#: Who the copy each save records; the change is dev-org's own read of GitHub.
_BY = "dev-org"


def to_backlog_task(issue: BoardIssue) -> BacklogTask:
    """The whole task a look's issue becomes in dev-org's own store.

    ``id`` and ``tracker_numbers`` carry the issue's GitHub number so every
    old reference to it stays resolvable; ``text`` is the issue body, ``labels``
    are kept in a stable order so an unchanged issue compares equal between
    looks. The GitHub ``prio:N`` lives in ``labels``; the domain priority band
    (P0/P1/P2) stays at its default here because GitHub still decides priority
    in this step.
    """
    return BacklogTask(
        id=f"t-GH-{issue.external_id}",
        title=issue.title,
        text=issue.body,
        status="open",
        labels=sorted(issue.labels),
        dependencies=sorted(f"t-GH-{number}" for number in issue.dependencies),
        author=issue.author,
        tracker_numbers={"github": _number(issue.external_id)},
    )


def loop_mirror_backlog(
    store: BacklogStore | None,
    *,
    by: str = _BY,
    at: Callable[[], datetime] | None = None,
    emit: Callable[[str, dict[str, object]], None] | None = None,
) -> Callable[[list[BoardIssue]], None]:
    """The loop's backlog-mirror step: save a look's issues as whole tasks.

    Returns a callable the loop runs at each look with the open issues, so the
    database gets the tasks at once and the history of every change begins
    here. Each issue is saved once; a save that changes nothing adds no change
    row, and one that does adds exactly one ``BacklogChange`` holding only the
    changed fields (the store's ``save_backlog_task`` decides). The step is
    best-effort: a store that cannot be reached, or a save that raises, is
    journaled once as ``backlog.mirror_failed`` and the look goes on — the
    mirror never raises, so picking never waits on the save. ``store`` may be
    None (the caller could not open it); ``at`` supplies the change time (the
    clock when omitted); ``emit`` is the loop's event sink for the journal.
    """
    now = at or (lambda: datetime.now(UTC))
    journal = emit or _no_journal

    def mirror(issues: list[BoardIssue]) -> None:
        if store is None:
            journal("backlog.mirror_failed", {"reason": "the store is not reachable"})
            return
        try:
            for issue in issues:
                store.save_backlog_task(to_backlog_task(issue), by=by, at=now())
        except Exception as error:  # noqa: BLE001 - an unreachable store never stops the look
            journal("backlog.mirror_failed", {"error": str(error)})

    return mirror


def _number(external_id: str) -> int:
    """The issue's number as an int, so ``tracker_numbers`` is stable; 0 when not a number."""
    try:
        return int(external_id)
    except ValueError:
        return 0


def _no_journal(event_type: str, payload: dict[str, object]) -> None:
    """Discard the journal line when the caller supplied no event sink."""
    del event_type, payload


__all__ = ["loop_mirror_backlog", "to_backlog_task"]
