"""The import edges whose removal alone lowers propagation cost most (issue #4205).

Each edge between two modules is taken out of the import graph on its own,
and the system's propagation cost is worked out again; the drop is the
edge's gain, in percentage points. Only the modules that reach the importer
can lose reach, so only their reach is counted again. The names that cross
an edge are what the importer takes from the imported module: a move of
those names is the cheapest way to remove it.
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Any

from dev_org.core.quality import propagation
from dev_org.core.quality.measure import module_of, target_module
from dev_org.core.quality.profile import CLEAN, Profile

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from dev_org.core.adapter_contracts.language import LanguageAdapter

Edge = tuple[str, str]


def crossings(imports: Mapping[str, Iterable[str]], profile: Profile = CLEAN) -> dict[Edge, set[str]]:
    """Per (importer, imported) edge, the names the importer takes; ``*`` for the whole module."""
    known = set(imports)
    out: dict[Edge, set[str]] = defaultdict(set)
    for mod, names in imports.items():
        for name in names:
            target = target_module(name, known, profile)
            if target and target != mod:
                out[(mod, target)].add(_crossing_name(name, target))
    return dict(out)


def _crossing_name(name: str, target: str) -> str:
    rest = name.removeprefix(target.removesuffix(".__init__")).lstrip(".")
    return rest or "*"


def gains(adjacency: Mapping[str, set[str]], modules: set[str]) -> dict[Edge, float]:
    """Each edge's drop in system propagation cost, in points, when it alone is removed."""
    callers = _reversed(adjacency)
    out: dict[Edge, float] = {}
    for a, targets in adjacency.items():
        hit = _ancestors(callers, a)
        for b in targets:
            out[(a, b)] = _drop(adjacency, (a, b), hit, len(modules))
    return out


def _drop(adjacency: Mapping[str, set[str]], edge: Edge, hit: set[str], total: int) -> float:
    """Only the modules in ``hit``, which reach the importer, can lose reach without ``edge``."""
    a, b = edge
    trimmed = {**adjacency, a: adjacency[a] - {b}}
    after = sum(propagation.reach(trimmed, hit).values())
    before = sum(propagation.reach(adjacency, hit).values())
    return round(100 * (before - after) / (total * total), 2)


def _reversed(adjacency: Mapping[str, set[str]]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = defaultdict(set)
    for a, targets in adjacency.items():
        for b in targets:
            out[b].add(a)
    return out


def _ancestors(callers: Mapping[str, set[str]], start: str) -> set[str]:
    seen = {start}
    stack = [start]
    while stack:
        for nxt in callers.get(stack.pop(), ()):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return seen


def ranked(imports: Mapping[str, Iterable[str]], top: int, profile: Profile = CLEAN) -> list[dict[str, Any]]:
    """The ``top`` edges by gain, highest first, ties by name: gain, importer, imported, names."""
    crossed = crossings(imports, profile)
    adjacency: dict[str, set[str]] = defaultdict(set)
    for a, b in crossed:
        adjacency[a].add(b)
    found = gains(adjacency, set(imports))
    order = sorted(found, key=lambda e: (-found[e], e))
    return [_row(e, found[e], crossed[e]) for e in order[:top]]


def _row(edge: Edge, gain: float, names: set[str]) -> dict[str, Any]:
    return {"gain": gain, "importer": edge[0], "imported": edge[1], "names": sorted(names)}


def costly(
    root: Path, top: int, *, adapter: LanguageAdapter, profile: Profile = CLEAN
) -> list[dict[str, Any]]:
    """The ``top`` costliest import edges of the tree at ``root``, read with ``adapter``."""
    imports: dict[str, list[str]] = defaultdict(list)
    for path in adapter.files(root):
        facts = adapter.read(root, path)
        imports[module_of(path.relative_to(root), profile)].extend(facts.imports or ())
    return ranked(imports, top, profile)


def line(row: Mapping[str, Any]) -> str:
    """One edge as the command prints it."""
    names = ", ".join(row["names"])
    return f"{row['gain']:>5.2f}  {row['importer']} -> {row['imported']}  ({names})"
