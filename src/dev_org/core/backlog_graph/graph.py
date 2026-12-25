"""The stored tasks read as one graph with an order (epic #4283, step 3).

This is the small backlog layer on top of :mod:`dev_org.graph`. It reads the
whole tasks the store keeps (issue #4286), makes each task a node and each
dependency an arrow, and answers the questions the loop, the commands and the
terminal view will share: which tasks are open, what comes first, and what
each task waits for. The graph library knows nothing of tasks, and this folder
knows nothing of the store's other records: it takes the store's narrow task
reader, never the whole ``Store``.

An arrow ``a -> b`` means "a waits for b". A task stays in the graph as
history once it is delivered or closed: it is still a node, but the order, the
waiting lists and the counts leave it out. A circle is refused with a named
error that lists the tasks in it, and a dependency on a task the store does
not know counts as open, so work never starts early.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.graph import Digraph

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from dev_org.state.models import BacklogTask


@runtime_checkable
class BacklogTaskReader(Protocol):
    """The narrow slice of the store this graph reads, never the whole ``Store``."""

    def all_backlog_tasks(self) -> list[BacklogTask]:
        """Every task in the backlog, ordered by ID."""
        ...


#: A task with one of these statuses is history: it stays a node, but the
#: order, the waiting lists and the counts leave it out.
HISTORY_STATUSES = ("closed", "delivered")


class CircleError(ValueError):
    """The tasks wait on each other in a circle, so none can come first."""

    def __init__(self, circle: tuple[str, ...]) -> None:
        """Keep the circle, from its first task back to it, and name it."""
        self.circle = circle
        super().__init__("a circle of tasks: " + " -> ".join(circle))


@dataclass(frozen=True)
class BacklogGraph:
    """The whole tasks as one graph, with the open ones asked apart."""

    tasks: Mapping[str, BacklogTask]
    _graph: Digraph[str]

    @classmethod
    def of(cls, tasks: Iterable[BacklogTask]) -> BacklogGraph:
        """A graph from the store's tasks: each task a node, each dependency an arrow.

        A task named only as a dependency is added as a node, open, so work
        never starts before the store knows it.
        """
        known = {task.id: task for task in tasks}
        arrows = {task.id: tuple(dict.fromkeys(task.dependencies)) for task in known.values()}
        return cls(known, Digraph.of(arrows))

    @cached_property
    def nodes(self) -> tuple[str, ...]:
        """Every node: known tasks and tasks only named as dependencies, in first-seen order."""
        return tuple(self._graph.arrows)

    def history(self) -> tuple[str, ...]:
        """The delivered or closed tasks that stay in the graph as history."""
        return tuple(
            task_id
            for task_id in self.nodes
            if task_id in self.tasks and self.tasks[task_id].status in HISTORY_STATUSES
        )

    def is_open(self, task_id: str) -> bool:
        """Whether a task is open; one the store does not know counts as open."""
        task = self.tasks.get(task_id)
        return task is None or task.status not in HISTORY_STATUSES

    def open_tasks(self) -> tuple[str, ...]:
        """Every open task, in first-seen order."""
        return tuple(task_id for task_id in self.nodes if self.is_open(task_id))

    def order(self) -> tuple[str, ...]:
        """The open tasks, each after all it waits on; raises ``CircleError`` on a circle."""
        circle = self._circles()
        if circle:
            raise CircleError(circle[0])
        return tuple(task_id for task_id in self._graph.order() if self.is_open(task_id))

    def waits_for(self, task_id: str) -> tuple[str, ...]:
        """The open tasks ``task_id`` waits on, directly or through others.

        A dependency that is delivered or closed is left out, but the open
        tasks beyond it stay, so a task whose blockers are done is ready and
        one held up further down is not.
        """
        return tuple(dep for dep in self._graph.reach(task_id) if self.is_open(dep))

    def _circles(self) -> list[tuple[str, ...]]:
        """Every circle, each written from its first task back to it."""
        out: list[tuple[str, ...]] = []
        for ring in self._graph.cycles():
            first = ring[0]
            back = next(target for target in self._graph.arrows[first] if target in ring)
            out.append(self._graph.closing_cycle(first, back) or ring)
        return out
