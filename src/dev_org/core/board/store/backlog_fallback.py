"""Pick from the stored tasks when GitHub's open issues cannot be read (issue #4301).

Epic #4283 keeps a copy of the backlog in dev-org's own store. When the read of
the open issues fails, the look may build its candidates from that stored
graph's open tasks, in dependency order, as long as the newest stored copy is
younger than :data:`MAX_STORED_AGE_S`. A stale, empty or unreachable store
gives no candidates, so stale work is never started. When GitHub answers this
module is never called, so GitHub still decides.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from dev_org.model.board.board import BoardIssue
from dev_org.model.names.labels import ACCEPTED_LABEL

if TYPE_CHECKING:
    from dev_org.core.board.issues.backlog_graph.graph import BacklogGraph
    from dev_org.foundation.state.models import BacklogTask

#: How old the newest stored copy may be before the look refuses it.
MAX_STORED_AGE_S = 6 * 60 * 60

#: The journal record of a look that fell back to the stored tasks, or refused to.
FALLBACK = "backlog.fallback"

Emit = Callable[[str, dict[str, object]], None]

#: The prefix of a stored task's ID before its GitHub issue number.
_TASK_PREFIX = "t-GH-"

__all__ = ["FALLBACK", "MAX_STORED_AGE_S", "stored_board", "stored_candidates"]


def stored_board(
    read_graph: Callable[[], tuple[BacklogGraph, float]],
    error: str,
    emit: Emit,
    unreadable: tuple[type[Exception], ...] = (OSError,),
) -> list[BoardIssue]:
    """The stored open tasks as the selector's board issues, in dependency order.

    Empty when the stored copy cannot be trusted; see :func:`stored_candidates`.
    """
    holder: list[BacklogGraph] = []

    def read() -> tuple[BacklogGraph, float]:
        graph, age = read_graph()
        holder.append(graph)
        return graph, age

    candidates = stored_candidates(read, error, emit, unreadable)
    return [_board_issue(holder[0], task) for _, task in candidates]


def _board_issue(graph: BacklogGraph, task: BacklogTask) -> BoardIssue:
    """One stored task as the selector sees an open issue.

    A dependency the store does not know counts as open, so the task waits.
    """
    states = {_number(dep): "open" if graph.is_open(dep) else "completed" for dep in task.dependencies}
    outside = _from_outside(task)
    return BoardIssue(
        external_id=_number(task.id),
        title=task.title,
        labels=frozenset(task.labels),
        body=task.text,
        dependencies=states,
        in_inbox=outside,
        # The copy cannot tell who added ready, so it never accepts an inbox issue (issue #6774).
        ready_by_operator=not outside,
    )


def _from_outside(task: BacklogTask) -> bool:
    """Whether a copied issue from a stranger still waits for the owner's acceptance (issue #4288)."""
    return task.history is not None and task.history.text_untrusted and ACCEPTED_LABEL not in task.labels


def _number(task_id: str) -> str:
    """The GitHub issue number of a stored task ID, ``t-GH-<n>`` -> ``<n>``."""
    return task_id.removeprefix(_TASK_PREFIX)


def stored_candidates(
    read_graph: Callable[[], tuple[BacklogGraph, float]],
    error: str,
    emit: Emit,
    unreadable: tuple[type[Exception], ...] = (OSError,),
) -> list[tuple[str, BacklogTask]]:
    """The stored open tasks in dependency order, or none when the copy cannot be trusted.

    ``read_graph`` returns the stored graph and the newest copy's age in
    seconds; ``unreadable`` names the errors an unreachable store raises, so
    the core never learns which database is behind it.
    """
    try:
        graph, age = read_graph()
    except unreadable as exc:
        emit(FALLBACK, {"error": error, "used": False, "why": f"store unreachable: {exc}"})
        return []
    candidates = [(task_id, graph.tasks[task_id]) for task_id in graph.order() if graph.is_open(task_id)]
    why = _refusal(candidates, age)
    payload: dict[str, object] = {"error": error, "age_s": round(age, 1), "used": not why}
    if why:
        emit(FALLBACK, {**payload, "why": why})
        return []
    emit(FALLBACK, payload)
    return candidates


def _refusal(candidates: list[tuple[str, BacklogTask]], age: float) -> str:
    """Why the stored copy may not be used, or an empty string when it may."""
    if age > MAX_STORED_AGE_S:
        return f"stored copy too old: {round(age)} s"
    if not candidates:
        return "store empty"
    return ""
