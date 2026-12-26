"""Named changes tried on the import graph, never in the code (issue #4267).

The graph library knows only nodes and arrows; this module names the changes
a cleanup plans on top of it: cut an import, join two modules, divide a
module. Each returns the new graph and the cycles and upward imports it would
add; a cut also returns the propagation cost before and after. No file changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from dev_org.core.quality.measure import import_edges
from dev_org.core.quality.profile import CLEAN, Profile
from dev_org.core.quality.propagation import cost
from dev_org.graph import Digraph

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from dev_org.core.adapter_contracts.language import FileFacts

#: The import graph a trial works on: each module and the modules it imports.
Graph = dict[str, frozenset[str]]


class UnknownPartError(LookupError):
    """A trial named a module or an import the graph does not hold; the message names it."""

    def __init__(self, what: str) -> None:
        """Keep ``what``, the part the graph does not hold, as the message."""
        super().__init__(what)
        self.what = what


@dataclass(frozen=True)
class Trial:
    """The graph after one named change, and what the change would add."""

    graph: Graph
    new_cycles: tuple[tuple[str, ...], ...]
    new_upward: tuple[tuple[str, str], ...]
    cost_before: float | None = None
    cost_after: float | None = None


def graph_of(adjacency: Mapping[str, Iterable[str]]) -> Graph:
    """Every module, imported ones too, with the modules it imports, self-imports left out."""
    names = set(adjacency) | {b for bs in adjacency.values() for b in bs}
    return {n: frozenset(b for b in adjacency.get(n, ()) if b != n) for n in names}


def _cycles(graph: Graph) -> set[tuple[str, ...]]:
    return set(Digraph.of({n: sorted(bs) for n, bs in sorted(graph.items())}).cycles())


def _upward(graph: Graph, rank: Mapping[str, int]) -> set[tuple[str, str]]:
    return {(a, b) for a, bs in graph.items() for b in bs if rank.get(b, 0) > rank.get(a, 0)}


def _total_cost(graph: Graph) -> float | None:
    counts = Digraph.of({n: sorted(bs) for n, bs in graph.items()}).reach_counts()
    return cost(counts.values(), len(graph))


def _trial(before: Graph, after: Graph, rank: Mapping[str, int]) -> Trial:
    cycles = sorted(_cycles(after) - _cycles(before))
    upward = sorted(_upward(after, rank) - _upward(before, rank))
    return Trial(after, tuple(cycles), tuple(upward))


def _known(graph: Graph, *modules: str) -> None:
    for module in modules:
        if module not in graph:
            what = f"no module {module!r} in the import graph"
            raise UnknownPartError(what)


def cut(graph: Graph, importer: str, imported: str, rank: Mapping[str, int]) -> Trial:
    """The graph without the import ``importer -> imported``, and its propagation cost before and after."""
    _known(graph, importer, imported)
    if imported not in graph[importer]:
        what = f"{importer!r} does not import {imported!r}"
        raise UnknownPartError(what)
    after = {**graph, importer: graph[importer] - {imported}}
    found = _trial(graph, after, rank)
    return Trial(after, found.new_cycles, found.new_upward, _total_cost(graph), _total_cost(after))


def join(graph: Graph, first: str, second: str, rank: Mapping[str, int]) -> Trial:
    """The graph with ``second`` merged into ``first``: each arrow to or from either is the joined one's."""
    _known(graph, first, second)

    def renamed(name: str) -> str:
        return first if name == second else name

    after: dict[str, frozenset[str]] = {}
    for name, targets in graph.items():
        key = renamed(name)
        after[key] = after.get(key, frozenset()) | {renamed(b) for b in targets}
    after[first] = after[first] - {first}
    return _trial(graph, after, rank)


def divide(graph: Graph, module: str, parts: Mapping[str, Iterable[str]], rank: Mapping[str, int]) -> Trial:
    """The graph with ``module`` divided into ``parts``, each part naming the modules it keeps importing.

    A module that imported the divided one now imports every part, the worst case
    until the names that cross are known.
    """
    _known(graph, module, *(b for bs in parts.values() for b in bs))
    after = {n: bs for n, bs in graph.items() if n != module}
    for name, targets in after.items():
        if module in targets:
            after[name] = (targets - {module}) | frozenset(parts)
    for part, kept in parts.items():
        after[part] = frozenset(kept)
    ranked = {**rank, **{part: rank.get(module, 0) for part in parts}}
    return _trial(graph, after, ranked)


def _rank(graph: Graph, profile: Profile) -> dict[str, int]:
    """Each module's layer rank from the profile; all alike when it names no layer."""
    if not profile.has_layers():
        return dict.fromkeys(graph, 0)
    return {m: profile.ranks.get(profile.layer_of(m), 0) for m in graph}


def _pair(spec: str) -> tuple[str, str]:
    first, sep, second = spec.partition(":")
    if not sep or not first or not second:
        what = f"{spec!r} is not two modules written A:B"
        raise UnknownPartError(what)
    return first, second


def tried(
    read: Mapping[str, list[FileFacts]], change: str, spec: str, profile: Profile = CLEAN
) -> dict[str, Any]:
    """Try ``change`` (``cut`` or ``join``) on the pair ``spec`` of the read tree, as numbers to print."""
    empty: dict[str, list[str]] = {a: [] for a in read}
    graph = graph_of(empty | _adjacency(import_edges(dict(read), profile)))
    first, second = _pair(spec)
    act = cut if change == "cut" else join
    found = act(graph, first, second, _rank(graph, profile))
    return {
        "change": change,
        "modules": [first, second],
        "propagation_cost_before": found.cost_before,
        "propagation_cost_after": found.cost_after,
        "new_cycles": [list(c) for c in found.new_cycles],
        "new_upward_imports": [list(e) for e in found.new_upward],
    }


def _adjacency(edges: Iterable[tuple[str, str]]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for a, b in edges:
        out.setdefault(a, []).append(b)
    return out


def lines(result: Mapping[str, Any]) -> list[str]:
    """The trial's result as the lines ``dev-org quality --try-cut`` or ``--try-join`` prints."""
    first, second = result["modules"]
    out = [f"{result['change']} {first} -> {second} (tried on the graph; no file changed)"]
    if result["change"] == "cut":
        out.append(
            f"propagation cost: {result['propagation_cost_before']} -> {result['propagation_cost_after']}"
        )
    out += [f"new cycle: {' -> '.join(c)}" for c in result["new_cycles"]] or ["new cycles: none"]
    out += [f"new upward import: {a} -> {b}" for a, b in result["new_upward_imports"]]
    return out
