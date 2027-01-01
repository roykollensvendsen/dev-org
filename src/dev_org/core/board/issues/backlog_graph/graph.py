"""dev-org's own backlog read as one graph: what is open, what comes first, what waits.

Each stored task is a node, and an arrow ``a -> b`` says task ``a`` waits for
task ``b`` (docs/design/own-backlog.md, step 3). A delivered or closed task
stays in the graph as history, but the order, the waiting lists and the
counts leave it out. A dependency on a task the store does not know counts
as open, so work never starts before what it waits for is done. A circle of
dependencies is refused, naming the tasks in it.

The graph questions themselves are asked of ``dev_org.foundation.support.graph``, which stores
nothing and knows nothing about tasks; the rules about tasks live here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from dev_org.foundation.support.graph import CycleError, Digraph

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from dev_org.foundation.state.models import BacklogTask

__all__ = ["HISTORY_STATUSES", "BacklogCircleError", "BacklogGraph", "TaskList"]


class TaskList(Protocol):
    """The one thing the graph reads from where tasks are kept: every task (issue #5094)."""

    def all_backlog_tasks(self) -> list[BacklogTask]:
        """Every task in the backlog, ordered by ID."""
        ...


#: The statuses of a task that is done with: it stays in the graph as history.
HISTORY_STATUSES = frozenset({"delivered", "closed"})


class BacklogCircleError(ValueError):
    """The tasks wait for each other in a circle, so none of them can come first."""

    def __init__(self, circle: tuple[str, ...]) -> None:
        """Keep the circle, written from its first task back to it, and name it."""
        self.circle = circle
        super().__init__(f"the tasks wait for each other in a circle: {' -> '.join(circle)}")


def _is_open(tasks: Mapping[str, BacklogTask], task_id: str) -> bool:
    task = tasks.get(task_id)
    return task is None or task.status not in HISTORY_STATUSES


@dataclass(frozen=True)
class BacklogGraph:
    """The backlog's tasks by ID, the whole graph, and the part still open.

    ``whole`` holds every task with every dependency, history included.
    ``ahead`` holds only the open tasks and the open tasks they wait for, so a
    delivered task in the middle of a chain no longer holds anything up.
    """

    tasks: Mapping[str, BacklogTask]
    whole: Digraph[str]
    ahead: Digraph[str]

    @classmethod
    def read(cls, store: TaskList) -> BacklogGraph:
        """The graph of every task the store keeps."""
        return cls.of(store.all_backlog_tasks())

    @classmethod
    def of(cls, tasks: Iterable[BacklogTask]) -> BacklogGraph:
        """The graph of these tasks; raises ``BacklogCircleError`` on a circle."""
        by_id = {task.id: task for task in sorted(tasks, key=lambda task: task.id)}
        whole = Digraph.of({task_id: task.dependencies for task_id, task in by_id.items()})
        try:
            whole.order()
        except CycleError as error:
            raise BacklogCircleError(tuple(map(str, error.ring))) from error
        still_open = {
            task_id: [dep for dep in whole.arrows[task_id] if _is_open(by_id, dep)]
            for task_id in by_id
            if _is_open(by_id, task_id)
        }
        return cls(by_id, whole, Digraph.of(still_open))

    def is_open(self, task_id: str) -> bool:
        """Whether the task is still to be done; a task the store does not know is."""
        return _is_open(self.tasks, task_id)

    def history(self) -> tuple[str, ...]:
        """The delivered and closed tasks, which stay in the graph, by ID."""
        return tuple(task_id for task_id in self.tasks if not self.is_open(task_id))

    def order(self) -> tuple[str, ...]:
        """The open tasks the store knows, each after every task it waits for."""
        return tuple(task_id for task_id in self.ahead.order() if task_id in self.tasks)

    def waits_for(self, task_id: str) -> tuple[str, ...]:
        """The open tasks this task waits for directly, unknown ones included."""
        return self.ahead.arrows.get(task_id, ())

    def waiting(self) -> tuple[str, ...]:
        """The open tasks that still wait for another, in order."""
        return tuple(task_id for task_id in self.order() if self.waits_for(task_id))

    def ready(self) -> tuple[str, ...]:
        """The open tasks that wait for nothing still open, in order."""
        return tuple(task_id for task_id in self.order() if not self.waits_for(task_id))

    def waiting_on(self, task_id: str) -> int:
        """How many open tasks wait for this one, directly or not; none for history."""
        if task_id not in self.ahead.arrows:
            return 0
        return sum(1 for other in self.ahead.reached_by(task_id) if other in self.tasks)
