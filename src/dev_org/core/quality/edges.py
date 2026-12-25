"""The import edges whose removal alone lowers propagation cost most (issue #4205).

Each edge between two modules is taken out on its own, and the drop in the
system's propagation cost (see :mod:`propagation`) is its gain, in points.
An edge another path already covers gains nothing; an edge that alone pulls
a subsystem along gains much. Each edge also names what crosses it: the
names the importer takes from the imported module, so a cleanup knows what
to move.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.quality.measure import import_edges, module_of, target_module
from dev_org.core.quality.profile import CLEAN, Profile

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from dev_org.core.adapter_contracts.language import FileFacts, LanguageAdapter


@dataclass(frozen=True)
class Edge:
    """One import edge, what removing it alone gains, and the names that cross it."""

    gain: float
    importer: str
    imported: str
    names: tuple[str, ...]

    def line(self) -> str:
        """The edge as one line of ``dev-org quality --edges``."""
        names = ", ".join(self.names) or "-"
        return f"{self.gain:>5.2f}  {self.importer} -> {self.imported}  {names}"


def gains(adjacency: Mapping[str, Iterable[str]], modules: Iterable[str]) -> dict[tuple[str, str], float]:
    """Each edge's drop in propagation cost, in points, when it alone is removed."""
    graph = _Bits.of(adjacency, modules)
    total = len(graph.names)
    if not total:
        return {}
    lost = graph.lost_reach()
    return {edge: round(100 * n / (total * total), 2) for edge, n in lost.items()}


def crossing(
    read: Mapping[str, list[FileFacts]], profile: Profile = CLEAN
) -> dict[tuple[str, str], set[str]]:
    """The names each importer takes from each module it imports, the module's own path left off."""
    known = set(read)
    names: dict[tuple[str, str], set[str]] = defaultdict(set)
    for mod, items in read.items():
        for name in (n for facts in items for n in facts.imports or ()):
            target = target_module(name, known, profile)
            if target and target != mod:
                names[(mod, target)].add(_crossing_name(name, target))
    return names


def _crossing_name(name: str, target: str) -> str:
    """``core.board.BoardIssue`` into ``core.board`` crosses as ``BoardIssue``; a whole module as itself."""
    path = target.removesuffix(".__init__")
    rest = name.removeprefix(path).removeprefix(".")
    return rest or path


def ranked(read: Mapping[str, list[FileFacts]], count: int, profile: Profile = CLEAN) -> list[Edge]:
    """The ``count`` edges whose removal alone lowers propagation cost most, largest gain first."""
    edges = import_edges(dict(read), profile)
    adjacency: dict[str, set[str]] = defaultdict(set)
    for a, b in edges:
        adjacency[a].add(b)
    names = crossing(read, profile)
    found = [
        Edge(gain, a, b, tuple(sorted(names.get((a, b), ()))))
        for (a, b), gain in gains(adjacency, read).items()
        if gain > 0
    ]
    found.sort(key=lambda e: (-e.gain, e.importer, e.imported))
    return found[:count]


def measure_ranked(
    root: Path, count: int, *, adapter: LanguageAdapter, profile: Profile = CLEAN
) -> list[Edge]:
    """Read the tree at ``root`` with ``adapter`` and rank its edges as :func:`ranked` does."""
    read: dict[str, list[FileFacts]] = defaultdict(list)
    for path in adapter.files(root):
        read[module_of(path.relative_to(root), profile)].append(adapter.read(root, path))
    return ranked(read, count, profile)


@dataclass
class _Bits:
    """The import graph as bit sets, one bit per module, for fast reach sums."""

    names: list[str]
    succ: list[list[int]]

    @classmethod
    def of(cls, adjacency: Mapping[str, Iterable[str]], modules: Iterable[str]) -> _Bits:
        names = sorted(set(modules) | set(adjacency) | {b for bs in adjacency.values() for b in bs})
        index = {n: i for i, n in enumerate(names)}
        succ = [sorted({index[b] for b in adjacency.get(n, ()) if b != n}) for n in names]
        return cls(names, succ)

    def reach(self, skip: tuple[int, int] | None = None) -> list[int]:
        """Each module's set of modules it depends on, as bits, with the edge ``skip`` left out."""
        out = []
        for start in range(len(self.names)):
            seen, stack = 0, [start]
            while stack:
                a = stack.pop()
                for b in self.succ[a]:
                    if (a, b) != skip and not seen >> b & 1:
                        seen |= 1 << b
                        stack.append(b)
            out.append(seen & ~(1 << start))
        return out

    def lost_reach(self) -> dict[tuple[str, str], int]:
        """Per edge, how many (module, dependency) pairs vanish when it alone is removed."""
        base = self.reach()
        order = _dependencies_first(self.succ)
        lost: dict[tuple[str, str], int] = {}
        for a, targets in enumerate(self.succ):
            for b in targets:
                n = self._lost_in_dag(base, order, (a, b)) if order else self._lost_by_search(base, (a, b))
                lost[(self.names[a], self.names[b])] = n
        return lost

    def _lost_by_search(self, base: list[int], edge: tuple[int, int]) -> int:
        after = self.reach(skip=edge)
        return sum(before.bit_count() - now.bit_count() for before, now in zip(base, after, strict=True))

    def _lost_in_dag(self, base: list[int], order: list[int], edge: tuple[int, int]) -> int:
        """Only ``a`` and the modules that reach it can lose reach; redo them, dependencies first."""
        a = edge[0]
        now: dict[int, int] = {}
        for m in order:
            if m != a and not base[m] >> a & 1:
                continue
            now[m] = self._joined(m, base, now, edge)
            if m == a and now[m] == base[a]:
                return 0
        return sum(base[m].bit_count() - bits.bit_count() for m, bits in now.items())

    def _joined(self, m: int, base: list[int], now: dict[int, int], edge: tuple[int, int]) -> int:
        bits = 0
        for c in self.succ[m]:
            if (m, c) != edge:
                bits |= 1 << c | now.get(c, base[c])
        return bits


def _dependencies_first(succ: list[list[int]]) -> list[int]:
    """The modules with each after all it imports; empty when the imports have a cycle."""
    waiting = [len(targets) for targets in succ]
    users = _users(succ)
    order = [m for m, n in enumerate(waiting) if n == 0]
    for m in order:
        for user in users[m]:
            waiting[user] -= 1
            if waiting[user] == 0:
                order.append(user)
    return order if len(order) == len(succ) else []


def _users(succ: list[list[int]]) -> list[list[int]]:
    """For each module, the modules that import it."""
    users: list[list[int]] = [[] for _ in succ]
    for a, targets in enumerate(succ):
        for b in targets:
            users[b].append(a)
    return users
