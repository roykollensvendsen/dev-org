"""The backlog's dependency graph: one place that builds, orders and checks it.

dev-org's issues wait on each other through their ``## Depends on`` lists,
and an epic waits on the slices whose body says ``Part of epic #N``. These
links must form a graph with no circle (post-mortem #540, where two issues
waited on each other and nothing moved). This module builds that graph from
the open board issues, gives an order the issues can be done in, names a
circle as ``#a -> #b -> #a`` when there is one, and says whether one new
link would close a circle. The grammar's ``circle`` check and the split
proposal's part check both ask this module, so the links are walked one way.

An edge ``a -> b`` means "a waits on b": b must be done before a.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.slice_parser import parse_slice

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from dev_org.core.board import BoardIssue
    from dev_org.state.store import GraphStore


class CircleError(ValueError):
    """The graph has a circle, so no dependency order exists."""

    def __init__(self, circle: tuple[int, ...]) -> None:
        """Keep the circle and name it in the message."""
        self.circle = circle
        super().__init__(f"a circle of dependencies: {circle_text(circle)}")


def circle_text(circle: Iterable[int]) -> str:
    """A circle written as ``#a -> #b -> #a``."""
    return " -> ".join(f"#{number}" for number in circle)


def _issue_number(issue: BoardIssue) -> int | None:
    try:
        return int(issue.external_id)
    except ValueError:
        return None


@dataclass(frozen=True)
class DependencyGraph:
    """Issues as nodes, each with the issues it waits on."""

    edges: Mapping[int, tuple[int, ...]]

    @classmethod
    def from_edges(cls, edges: Mapping[int, Iterable[int]]) -> DependencyGraph:
        """A graph from a map of node to the nodes it waits on."""
        return cls({node: tuple(targets) for node, targets in edges.items()})

    @classmethod
    def from_issues(cls, issues: Iterable[BoardIssue]) -> DependencyGraph:
        """The graph of the board: ``## Depends on`` items and epic membership.

        A slice that says ``Part of epic #E`` adds the edge ``E -> slice``:
        the epic is done only when its parts are.
        """
        edges: dict[int, list[int]] = {}
        for issue in issues:
            number = _issue_number(issue)
            if number is None:
                continue
            form = parse_slice(issue.body)
            targets = edges.setdefault(number, [])
            targets.extend(n for n in form.depends_on if n not in targets)
            if form.epic is not None:
                parts = edges.setdefault(form.epic, [])
                if number not in parts:
                    parts.append(number)
        return cls.from_edges(edges)

    def nodes(self) -> tuple[int, ...]:
        """Every node, those named only as a target included, in first-seen order."""
        seen: dict[int, None] = {}
        for node, targets in self.edges.items():
            seen.setdefault(node, None)
            for target in targets:
                seen.setdefault(target, None)
        return tuple(seen)

    def path(self, start: int, goal: int) -> tuple[int, ...] | None:
        """The first path of waits from ``start`` to ``goal``, both included."""
        stack: list[tuple[int, tuple[int, ...]]] = [(start, (start,))]
        seen: set[int] = set()
        while stack:
            node, trail = stack.pop()
            for target in self.edges.get(node, ()):
                if target == goal:
                    return (*trail, target)
                if target not in seen:
                    seen.add(target)
                    stack.append((target, (*trail, target)))
        return None

    def closing_circle(self, source: int, target: int) -> tuple[int, ...] | None:
        """The circle that the new edge ``source -> target`` would close, or None.

        A self-link is the circle ``#n -> #n``; otherwise the edge closes a
        circle exactly when ``target`` already waits, through some chain, on
        ``source``.
        """
        if source == target:
            return (source, source)
        back = self.path(target, source)
        return None if back is None else (source, *back)

    def find_circle(self) -> tuple[int, ...] | None:
        """One circle in the graph, written from its first node back to it, or None."""
        for node in self.nodes():
            for target in self.edges.get(node, ()):
                if target == node:
                    return (node, node)
                back = self.path(target, node)
                if back is not None:
                    return (node, *back)
        return None

    def order(self) -> tuple[int, ...]:
        """Every node, each after all it waits on; raises CircleError on a circle."""
        circle = self.find_circle()
        if circle is not None:
            raise CircleError(circle)
        done: dict[int, None] = {}

        def visit(node: int) -> None:
            if node in done:
                return
            for target in self.edges.get(node, ()):
                visit(target)
            done[node] = None

        for node in self.nodes():
            visit(node)
        return tuple(done)


#: The event a refused board change writes: the edge and the circle it would close.
CIRCLE_REFUSED = "graph.circle_refused"


def take_in(kept: DependencyGraph, board: DependencyGraph) -> tuple[DependencyGraph, list[tuple[int, ...]]]:
    """The kept graph after the board's proposals, and the circles refused.

    The board proposes, for every node it shows, the nodes that node waits
    on. A dropped link is always taken, since removing one never closes a
    circle. A new link is taken only when it closes no circle with what is
    kept and taken so far; otherwise it is left out and its circle returned.
    A node the board does not show keeps its kept links.
    """
    edges = {node: list(targets) for node, targets in kept.edges.items()}
    for node, targets in board.edges.items():
        edges[node] = [target for target in edges.get(node, []) if target in targets]
    refused: list[tuple[int, ...]] = []
    for node, targets in board.edges.items():
        for target in targets:
            if target in edges[node]:
                continue
            circle = DependencyGraph.from_edges(edges).closing_circle(node, target)
            if circle is None:
                edges[node].append(target)
            else:
                refused.append(circle)
    return DependencyGraph.from_edges(edges), refused


@dataclass(frozen=True)
class GraphKeeper:
    """Keep the board's dependency graph in the store, one look at a time.

    The store owns the graph (issue #1249); the board only proposes. Each
    look reads the kept graph, takes in the board's changes that keep it
    free of circles, saves the result, and emits one ``graph.circle_refused``
    event per refused link, naming the circle. Used as the loop's board
    keeping step, it is called with the open issues of the look.
    """

    store: GraphStore
    emit: Callable[[str, dict[str, object]], None]

    def __call__(self, issues: Iterable[BoardIssue]) -> DependencyGraph:
        """Take in this look's board and return the graph now kept."""
        kept = DependencyGraph.from_edges(self.store.load_dependency_graph())
        graph, refused = take_in(kept, DependencyGraph.from_issues(issues))
        if graph.edges != kept.edges:
            self.store.save_dependency_graph(graph.edges)
        for circle in refused:
            self.emit(
                CIRCLE_REFUSED,
                {"source": circle[0], "target": circle[1], "circle": circle_text(circle)},
            )
        return graph
