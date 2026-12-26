"""``dev-org show <issue>`` read from dev-org's own backlog when GitHub is lost.

CLI-R18: a source that cannot be read gives the alarm, and the command prints
what the other sources give. The read line names the backlog as the source,
so the copy is never taken as fresh; an issue the backlog does not hold reads
as not known, never as closed or empty (CLI-R8).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.commands import durable_store
from dev_org.core.backlog_graph.lookup import task_for_issue

if TYPE_CHECKING:
    from dev_org.state.store import BacklogStore

__all__ = ["backlog_lines"]

READ_LINE = "read    the board could not be read; shown from dev-org's own backlog"


def _backlog() -> BacklogStore | None:
    """The durable store, read-only, or None when it cannot be reached."""
    try:
        return durable_store.open_store(read_only=True)
    except OSError, RuntimeError, ValueError:
        return None


def backlog_lines(number: str, store: BacklogStore | None = None) -> list[str]:
    """The lines ``show`` prints for the issue from the backlog alone."""
    store = store if store is not None else _backlog()
    task = task_for_issue(store.all_backlog_tasks(), number) if store is not None else None
    if task is None:
        return [f"#{number}  not known", READ_LINE, "state   not known: the backlog holds no such issue"]
    waits = ", ".join(f"#{dep}" for dep in task.dependencies) or "nothing"
    return [f"#{number}  {task.title}", READ_LINE, f"state   {task.status}", f"waits   {waits}"]
