"""One issue's task in the backlog graph, and when the graph was last filled (issue #5266).

Epic #4283 asks that every old issue can be looked up without GitHub. The
backlog graph keeps closed and delivered tasks as history, so a closed issue
can be read from it. Each task remembers its number in each tracker; the
caller names the tracker, so this layer knows no tracker by name.

The graph is filled from the tracker at each look, and each fill that changes
a task keeps one change row. The newest row is when the graph was last
filled with something new, which a reader shows beside the answer so an old
copy never passes for a fresh one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

    from dev_org.core.board.issues.backlog_graph.graph import BacklogGraph
    from dev_org.foundation.state.models import BacklogChange, BacklogTask

__all__ = ["last_filled", "task_of_issue"]


def task_of_issue(graph: BacklogGraph, number: int, *, tracker: str) -> BacklogTask | None:
    """The task whose number in ``tracker`` is ``number``, history included; None when none is."""
    return next((task for task in graph.tasks.values() if task.tracker_numbers.get(tracker) == number), None)


def last_filled(changes: Iterable[BacklogChange]) -> datetime | None:
    """The moment of the newest kept change, or None when the graph was never filled."""
    return max((change.changed_at for change in changes), default=None)
