"""Questions about a directed graph, and changes that each give a new one.

An arrow ``a -> b`` means "a depends on b". A node is any hashable value; this
folder knows nothing of issues, modules, files or stores. A cycle is allowed
in a graph and can be asked for: whether to refuse one is the caller's rule.

This is a front over ``networkx``: only ``_engine.py`` imports it, and only when
a question needs it. Callers hand in plain mappings and get plain values back,
always in the same order for the same input (docs/design/graph-library.md, contracts/graph.md).
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Hashable, Iterable, Mapping

    from dev_org.graph._engine import Engine

__all__ = ["CycleError", "Digraph", "UnknownNodeError"]


class CycleError(ValueError):
    """The graph has a cycle, so none of its nodes can come first."""

    def __init__(self, ring: tuple[Hashable, ...]) -> None:
        """Keep the ring, written from its first node back to it, and name it."""
        self.ring = ring
        super().__init__(f"no order, a cycle: {' -> '.join(map(str, ring))}")


class UnknownNodeError(LookupError):
    """A question about a node the graph does not have."""

    def __init__(self, node: Hashable) -> None:
        """Keep the node and name it."""
        self.node = node
        super().__init__(f"not in the graph: {node}")


@dataclass(frozen=True)
class Digraph[N: Hashable]:
    """Every node with the nodes it depends on, in the order they were first named."""

    arrows: Mapping[N, tuple[N, ...]]

    @classmethod
    def of(cls, arrows: Mapping[N, Iterable[N]]) -> Digraph[N]:
        """A graph from a map of node to targets; a node named only as a target is added."""
        out = {node: tuple(dict.fromkeys(targets)) for node, targets in arrows.items()}
        for target in [t for targets in out.values() for t in targets]:
            out.setdefault(target, ())
        return cls(out)

    @cached_property
    def _engine(self) -> Engine[N]:
        from dev_org.graph._engine import Engine  # noqa: PLC0415 - networkx is slow to load, so only when asked

        return Engine(self.arrows)

    @cached_property
    def _place(self) -> dict[N, int]:
        return {node: i for i, node in enumerate(self.arrows)}

    def _in_order(self, nodes: Iterable[N]) -> tuple[N, ...]:
        return tuple(sorted(nodes, key=self._place.__getitem__))

    def _known(self, *nodes: N) -> None:
        for node in nodes:
            if node not in self.arrows:
                raise UnknownNodeError(node)

    def cycles(self) -> list[tuple[N, ...]]:
        """Each group of nodes that depend on each other in a ring; a node that names itself is one."""
        groups = [self._in_order(group) for group in self._engine.rings()]
        rings = [g for g in groups if len(g) > 1 or g[0] in self.arrows[g[0]]]
        return sorted(rings, key=lambda g: self._place[g[0]])

    def closing_cycle(self, a: N, b: N) -> tuple[N, ...] | None:
        """The shortest ring the arrow ``a -> b`` would close, as ``(a, b, ..., a)``, or None."""
        self._known(a, b)
        if a == b:
            return (a, a)
        back = self._engine.path(b, a)
        return None if back is None else (a, *back)

    def order(self) -> tuple[N, ...]:
        """Every node after all it depends on; raises ``CycleError`` when there is a cycle."""
        for ring in self.cycles():
            first = ring[0]
            back = next(t for t in self.arrows[first] if t in ring)
            raise CycleError(self.closing_cycle(first, back) or ring)
        return tuple(self._engine.postorder())

    def levels(self) -> dict[N, int]:
        """How deep each node lies: 0 depends on nothing, and the nodes of one cycle share a level."""
        level: dict[N, int] = {}
        for members, below in self._engine.rings_from_below():
            level |= dict.fromkeys(members, 1 + max((level[node] for node in below), default=-1))
        return {node: level[node] for node in self.arrows}

    def reach(self, node: N) -> tuple[N, ...]:
        """All that ``node`` depends on, directly or not, itself left out."""
        self._known(node)
        return self._in_order(self._engine.below(node))

    def reached_by(self, node: N) -> tuple[N, ...]:
        """All that depends on ``node``, directly or not, itself left out."""
        self._known(node)
        return self._in_order(self._engine.above(node))

    def reach_counts(self) -> dict[N, int]:
        """How many other nodes each node depends on.

        One pass over the whole graph, each set of nodes kept as the bits of a
        number. Asking once per node gives the same, but on 3600 nodes it took
        2.2 seconds against 0.03.
        """
        reached: dict[N, int] = {}
        for members, below in self._engine.rings_from_below():
            bits = sum(1 << self._place[node] for node in members)
            for node in below:
                bits |= reached[node]
            reached |= dict.fromkeys(members, bits)
        return {node: reached[node].bit_count() - 1 for node in self.arrows}

    def connected_groups(self) -> list[tuple[N, ...]]:
        """The groups with no arrow between them, whichever way the arrows point."""
        groups = [self._in_order(group) for group in self._engine.connected()]
        return sorted(groups, key=lambda g: self._place[g[0]])
