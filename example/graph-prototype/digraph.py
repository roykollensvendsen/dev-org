# ruff: noqa: E501, EM102, INP001, TRY003 - a prototype, not for main
"""A prototype of the general graph library: nodes, arrows and answers, nothing about dev-org.

An arrow ``a -> b`` means "a depends on b". A graph never changes; each
change gives a new one. Cycles are allowed and can be asked for.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Hashable, Iterable, Mapping


class CycleError(ValueError):
    """The graph has a cycle, so nothing in it comes first."""


@dataclass(frozen=True)
class Digraph[N: Hashable]:
    """Every node with the nodes it depends on, in the order they were given."""

    arrows: Mapping[N, tuple[N, ...]]

    @classmethod
    def of(cls, arrows: Mapping[N, Iterable[N]]) -> Digraph[N]:
        """A graph from a map of node to targets; a node named only as a target is added."""
        out = {node: tuple(dict.fromkeys(targets)) for node, targets in arrows.items()}
        for target in [t for targets in out.values() for t in targets]:
            out.setdefault(target, ())
        return cls(out)

    # --- questions -------------------------------------------------------

    def edges(self) -> list[tuple[N, N]]:
        """Every arrow as a pair."""
        return [(a, b) for a, targets in self.arrows.items() for b in targets]

    def flipped(self) -> Digraph[N]:
        """The same graph with every arrow turned round."""
        out: dict[N, list[N]] = {node: [] for node in self.arrows}
        for a, b in self.edges():
            out[b].append(a)
        return Digraph.of(out)

    def reach(self, start: N) -> set[N]:
        """All that ``start`` depends on, itself left out."""
        seen: set[N] = set()
        stack = [start]
        while stack:
            for target in self.arrows[stack.pop()]:
                if target not in seen:
                    seen.add(target)
                    stack.append(target)
        return seen - {start}

    def groups(self) -> list[tuple[N, ...]]:
        """The strongly connected groups, each after the groups it depends on (Tarjan, iterative)."""
        index: dict[N, int] = {}
        low: dict[N, int] = {}
        open_: dict[N, None] = {}
        out: list[tuple[N, ...]] = []
        for root in self.arrows:
            if root in index:
                continue
            index[root] = low[root] = len(index)
            open_[root] = None
            work = [(root, iter(self.arrows[root]))]
            while work:
                node, targets = work[-1]
                target = next(targets, None)
                if target is None:
                    work.pop()
                    if work:
                        low[work[-1][0]] = min(low[work[-1][0]], low[node])
                    if low[node] == index[node]:
                        members = []
                        while not members or members[-1] != node:
                            members.append(open_.popitem()[0])
                        out.append(tuple(reversed(members)))
                elif target not in index:
                    index[target] = low[target] = len(index)
                    open_[target] = None
                    work.append((target, iter(self.arrows[target])))
                elif target in open_:
                    low[node] = min(low[node], index[target])
        return out

    def cycles(self) -> list[tuple[N, ...]]:
        """Each group of nodes that depend on each other in a ring, a self-arrow included."""
        return [g for g in self.groups() if len(g) > 1 or g[0] in self.arrows[g[0]]]

    def order(self) -> list[N]:
        """Every node after all it depends on; refuses a graph with a cycle."""
        found = self.cycles()
        if found:
            raise CycleError(f"no order: {found[0]} depend on each other")
        return [node for group in self.groups() for node in group]

    def levels(self) -> dict[N, int]:
        """How deep each node lies: 0 depends on nothing; the nodes of one cycle share a level."""
        level: dict[N, int] = {}
        for group in self.groups():
            below = [level[t] for n in group for t in self.arrows[n] if t not in group]
            level |= dict.fromkeys(group, max(below, default=-1) + 1)
        return level

    def reach_counts(self) -> dict[N, int]:
        """How many other nodes each node depends on, worked out in one pass for the whole graph."""
        bit = {node: 1 << i for i, node in enumerate(self.arrows)}
        mask: dict[N, int] = {}
        for group in self.groups():
            total = 0
            for node in group:
                total |= bit[node]
                for target in self.arrows[node]:
                    total |= mask.get(target, 0)
            mask |= dict.fromkeys(group, total)
        return {node: m.bit_count() - 1 for node, m in mask.items()}

    def redundant(self) -> list[tuple[N, N]]:
        """Arrows a longer path already says; meant for a graph with no cycle."""
        reaches = {node: self.reach(node) for node in self.arrows}
        return [(a, b) for a, b in self.edges() if any(b in reaches[c] for c in self.arrows[a] if c != b)]

    # --- changes, each a new graph --------------------------------------

    def with_edge(self, a: N, b: N) -> Digraph[N]:
        """The graph with ``a -> b`` added."""
        return Digraph.of({**self.arrows, a: (*self.arrows.get(a, ()), b)})

    def without_edge(self, a: N, b: N) -> Digraph[N]:
        """The graph with ``a -> b`` removed; refuses an arrow that is not there."""
        if b not in self.arrows.get(a, ()):
            raise KeyError(f"no arrow {a} -> {b}")
        return Digraph({**self.arrows, a: tuple(t for t in self.arrows[a] if t != b)})

    def without_node(self, gone: N) -> Digraph[N]:
        """The graph with ``gone`` and every arrow to or from it removed."""
        return Digraph({n: tuple(t for t in ts if t != gone) for n, ts in self.arrows.items() if n != gone})

    def merged(self, name_of: Mapping[N, N]) -> Digraph[N]:
        """The graph with each node renamed by ``name_of``; nodes given one name become one."""
        out: dict[N, list[N]] = {}
        for node, targets in self.arrows.items():
            new = name_of.get(node, node)
            out.setdefault(new, []).extend(t for t in (name_of.get(x, x) for x in targets) if t != new)
        return Digraph.of(out)

    def split(self, node: N, parts: Mapping[N, Iterable[N]], callers: Mapping[N, Iterable[N]]) -> Digraph[N]:
        """``node`` replaced by ``parts`` (each with its targets); ``callers`` says which parts each caller needs."""
        lost = set(self.arrows[node]) - {t for targets in parts.values() for t in targets}
        unplaced = {a for a, b in self.edges() if b == node and a != node} - set(callers)
        if lost or unplaced:
            raise ValueError(f"split of {node} leaves out targets {lost} and callers {unplaced}")
        out: dict[N, tuple[N, ...]] = {}
        for a, targets in self.arrows.items():
            if a == node:
                out |= {part: tuple(ts) for part, ts in parts.items()}
            else:
                out[a] = tuple(x for t in targets for x in (callers[a] if t == node else (t,)))
        return Digraph.of(out)
