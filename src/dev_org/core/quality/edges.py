"""The import edges whose removal alone lowers propagation cost most (issue #4205).

Each edge between two modules is taken out on its own and the system's
propagation cost worked out again; the fall is the edge's gain, in points.
The names that cross the edge say what a move would have to carry.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.quality import propagation
from dev_org.core.quality.measure import module_of, target_module
from dev_org.core.quality.profile import CLEAN, Profile

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from dev_org.core.adapter_contracts.language import LanguageAdapter

Edge = tuple[str, str]


@dataclass(frozen=True)
class EdgeGain:
    """One import edge, how much its removal lowers propagation cost, and the names crossing it."""

    gain: float
    importer: str
    imported: str
    names: tuple[str, ...]

    def line(self) -> str:
        """The line ``dev-org quality --edges`` prints for this edge."""
        return f"{self.gain:5.2f}  {self.importer} -> {self.imported}  ({', '.join(self.names)})"


def _system_cost(edges: Mapping[Edge, object], modules: list[str]) -> float:
    adjacency: dict[str, set[str]] = defaultdict(set)
    for a, b in edges:
        adjacency[a].add(b)
    reaches = propagation.reach(adjacency, modules).values()
    return 100 * sum(r + 1 for r in reaches) / max(len(modules) ** 2, 1)


def ranked(crossing: Mapping[Edge, tuple[str, ...]], modules: list[str]) -> list[EdgeGain]:
    """Every edge of ``crossing``, the one whose removal lowers propagation cost most first."""
    base = _system_cost(crossing, modules)
    gains = []
    for edge, names in crossing.items():
        rest = {e: n for e, n in crossing.items() if e != edge}
        gains.append(EdgeGain(round(base - _system_cost(rest, modules), 2), *edge, names))
    return sorted(gains, key=lambda g: (-g.gain, g.importer, g.imported))


def _short(name: str, target: str) -> str:
    """The imported name with its module's path left off: ``board.Board`` becomes ``Board``."""
    prefix = target.removesuffix(".__init__") + "."
    return name.removeprefix(prefix) or name


def crossing_names(
    root: Path, *, adapter: LanguageAdapter, profile: Profile = CLEAN
) -> tuple[dict[Edge, tuple[str, ...]], list[str]]:
    """The names each (importer, imported) edge carries in the tree at ``root``, and every module."""
    named = [(module_of(p.relative_to(root), profile), p) for p in adapter.files(root)]
    known = {module for module, _ in named}
    found: dict[Edge, set[str]] = defaultdict(set)
    for module, path in named:
        for name in adapter.read(root, path).imports or ():
            target = target_module(name, known, profile)
            if target and target != module:
                found[(module, target)].add(_short(name, target))
    return {e: tuple(sorted(n)) for e, n in found.items()}, sorted(known)


def costliest(
    root: Path, count: int, *, adapter: LanguageAdapter, profile: Profile = CLEAN
) -> list[EdgeGain]:
    """The ``count`` edges of the tree at ``root`` whose removal alone lowers propagation cost most."""
    crossing, modules = crossing_names(root, adapter=adapter, profile=profile)
    return ranked(crossing, modules)[:count]
