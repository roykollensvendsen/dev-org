"""The backlog's dependency graph: reads issues and keeps them in the store.

dev-org's issues wait on each other through their ``## Depends on`` lists,
and an epic waits on the slices whose body says ``Part of epic #N``. These
links must form a graph with no circle (post-mortem #540, where two issues
waited on each other and nothing moved). This module reads the open board
issues into a graph, keeps that graph in the store, and refuses a link that
would close a circle. The circle and order questions are the shared graph
library's (docs/design/graph-library.md); only the reading, the refusing and
the keeping live here.

An edge ``a -> b`` means "a waits on b": b must be done before a.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING

from dev_org.core.slice_parser import parse_slice
from dev_org.graph import Digraph

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from dev_org.core.board import BoardIssue
    from dev_org.core.slice_parser import SliceForm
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
    """Issues as nodes, each with the issues it waits on.

    The links are read here from the board; the circle, path and order
    answers are the shared graph library's, asked through ``self._graph``.
    """

    edges: Mapping[int, tuple[int, ...]]

    @classmethod
    def from_edges(cls, edges: Mapping[int, Iterable[int]]) -> DependencyGraph:
        """A graph from a map of node to the nodes it waits on."""
        return cls({node: tuple(targets) for node, targets in edges.items()})

    @classmethod
    def from_issues(
        cls,
        issues: Iterable[BoardIssue],
        *,
        parse: Callable[[str], SliceForm] = parse_slice,
    ) -> DependencyGraph:
        """The graph of the board: ``## Depends on`` items and epic membership.

        A slice that says ``Part of epic #E`` adds the edge ``E -> slice``:
        the epic is done only when its parts are. ``parse`` reads one issue's
        body; it defaults to the grammar's ``parse_slice``, and a caller that
        does not want this module to lean on the parser hands one in.
        """
        edges: dict[int, list[int]] = {}
        for issue in issues:
            number = _issue_number(issue)
            if number is None:
                continue
            form = parse(issue.body)
            targets = edges.setdefault(number, [])
            targets.extend(n for n in form.depends_on if n not in targets)
            if form.epic is not None:
                parts = edges.setdefault(form.epic, [])
                if number not in parts:
                    parts.append(number)
        return cls.from_edges(edges)

    @cached_property
    def _graph(self) -> Digraph[int]:
        return Digraph.of(self.edges)

    def nodes(self) -> tuple[int, ...]:
        """Every node, those named only as a target included, in first-seen order."""
        return tuple(self._graph.arrows)

    def cycles(self) -> list[tuple[int, ...]]:
        """Every circle, each written from its first node back to it."""
        out: list[tuple[int, ...]] = []
        for ring in self._graph.cycles():
            first = ring[0]
            back = next(target for target in self._graph.arrows[first] if target in ring)
            circle = self._graph.closing_cycle(first, back) or ring
            out.append(circle)
        return out

    def closing_circle(self, source: int, target: int) -> tuple[int, ...] | None:
        """The circle that the new edge ``source -> target`` would close, or None.

        A self-link is the circle ``#n -> #n``; otherwise the edge closes a
        circle exactly when ``target`` already waits, through some chain, on
        ``source``.
        """
        if source == target:
            return (source, source)
        if source not in self._graph.arrows or target not in self._graph.arrows:
            return None
        return self._graph.closing_cycle(source, target)

    def find_circle(self) -> tuple[int, ...] | None:
        """One circle in the graph, written from its first node back to it, or None."""
        circles = self.cycles()
        return circles[0] if circles else None

    def order(self) -> tuple[int, ...]:
        """Every node, each after all it waits on; raises CircleError on a circle."""
        circle = self.find_circle()
        if circle is not None:
            raise CircleError(circle)
        return self._graph.order()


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
    parse: Callable[[str], SliceForm] = parse_slice

    def __call__(self, issues: Iterable[BoardIssue]) -> None:
        """Take in this look's board and keep the result."""
        kept = DependencyGraph.from_edges(self.store.load_dependency_graph())
        graph, refused = take_in(kept, DependencyGraph.from_issues(issues, parse=self.parse))
        if graph.edges != kept.edges:
            self.store.save_dependency_graph(graph.edges)
        for circle in refused:
            self.emit(
                CIRCLE_REFUSED,
                {"source": circle[0], "target": circle[1], "circle": circle_text(circle)},
            )
