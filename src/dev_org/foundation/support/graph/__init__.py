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

    from dev_org.foundation.support.graph._engine import Engine

__all__ = ["CycleError", "Digraph", "UnknownNodeError", "UnplacedArrowError"]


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


class UnplacedArrowError(ValueError):
    """A split left an arrow of the node it splits in neither half."""

    def __init__(self, arrow: tuple[Hashable, Hashable]) -> None:
        """Keep the arrow and name it."""
        self.arrow = arrow
        super().__init__(f"no half keeps the arrow {arrow[0]} -> {arrow[1]}")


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
        from dev_org.foundation.support.graph._engine import Engine  # noqa: PLC0415 - networkx is slow to load, so only when asked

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

    def without_edge(self, a: N, b: N) -> Digraph[N]:
        """A new graph without the arrow ``a -> b``; the nodes stay."""
        self._known(a, b)
        return Digraph({n: tuple(t for t in ts if (n, t) != (a, b)) for n, ts in self.arrows.items()})

    def with_edge(self, a: N, b: N) -> Digraph[N]:
        """A new graph with the arrow ``a -> b`` added; a new node is added last."""
        return Digraph.of({**self.arrows, a: (*self.arrows.get(a, ()), b)})

    def merged(self, a: N, b: N, into: N) -> Digraph[N]:
        """A new graph where ``a`` and ``b`` are one node ``into``, in the place of ``a``."""
        self._known(a, b)
        one = {a: into, b: into}
        out: dict[N, tuple[N, ...]] = {}
        for node, targets in self.arrows.items():
            name = one.get(node, node)
            joined = (*out.get(name, ()), *(one.get(t, t) for t in targets))
            out[name] = tuple(t for t in dict.fromkeys(joined) if t != into or name != into)
        return Digraph(out)

    def split(self, node: N, halves: Mapping[N, Iterable[N]]) -> Digraph[N]:
        """A new graph where ``node`` is the ``halves``; each half names the neighbours whose arrows it keeps.

        An arrow out of ``node`` goes to the half naming its target, an arrow
        into it to the half naming its source. Raises ``UnplacedArrowError``
        for the first arrow no half names.
        """
        self._known(node)
        keeper = {n: half for half, ns in halves.items() for n in ns}
        self._all_placed(node, keeper)
        out: dict[N, tuple[N, ...]] = {}
        for n, targets in self.arrows.items():
            if n != node:
                out[n] = _renamed(targets, node, keeper.get(n, node))
                continue
            out |= {half: tuple(t for t in targets if keeper[t] == half) for half in halves}
        return Digraph(out)

    def _all_placed(self, node: N, keeper: Mapping[N, N]) -> None:
        for arrow in self._arrows_of(node):
            if _neighbour(arrow, node) not in keeper:
                raise UnplacedArrowError(arrow)

    def _arrows_of(self, node: N) -> list[tuple[N, N]]:
        """Every arrow out of ``node``, then every arrow into it, in the graph's order."""
        into = [(s, node) for s, targets in self.arrows.items() if node in targets and s != node]
        return [(node, t) for t in self.arrows[node]] + into


def _renamed[N: Hashable](targets: tuple[N, ...], old: N, new: N) -> tuple[N, ...]:
    """The targets with ``old`` named ``new``, each still once."""
    return tuple(dict.fromkeys(new if t == old else t for t in targets))


def _neighbour[N: Hashable](arrow: tuple[N, N], node: N) -> N | None:
    """The other end of an arrow of ``node``; None for an arrow from ``node`` to itself."""
    a, b = arrow
    if a == b:
        return None
    return b if a == node else a
