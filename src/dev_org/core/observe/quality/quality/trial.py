"""Named changes tried on the import graph, never in the code (issue #4267).

The graph library knows only nodes and arrows; this module names the changes
a cleanup plans on top of it: cut an import, join two modules, divide a
module. Each returns the new graph and the cycles and upward imports it would
add; a cut also returns the propagation cost before and after. A cut may be
tried with the imports the change adds in its place, because a real change
seldom removes an import without adding one (issue #5384). No file changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from dev_org.core.observe.quality.quality.measure import import_edges, target_module
from dev_org.core.observe.quality.quality.profile import CLEAN, Profile
from dev_org.core.observe.quality.quality.propagation import cost
from dev_org.foundation.support.graph import Digraph

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from dev_org.model.contracts.adapter_contracts.language import FileFacts

#: The import graph a trial works on: each module and the modules it imports.
Graph = dict[str, frozenset[str]]


class UnknownPartError(LookupError):
    """A trial named a module or an import the graph does not hold; the message names it."""

    def __init__(self, what: str) -> None:
        """Keep ``what``, the part the graph does not hold, as the message."""
        super().__init__(what)
        self.what = what


class SameNodeError(UnknownPartError):
    """An added import whose two ends are one node of the graph, so it adds no arrow (issue #5384)."""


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


def cut_and_add(
    graph: Graph, importer: str, imported: str, adds: Iterable[tuple[str, str]], rank: Mapping[str, int]
) -> Trial:
    """The graph without ``importer -> imported`` and with each added import, and the cost both ways.

    An end of an added import the graph does not hold is a module not built yet, added as a new node.
    """
    after = dict(cut(graph, importer, imported, rank).graph)
    for source, target in adds:
        after[source] = after.get(source, frozenset()) | {target}
        after.setdefault(target, frozenset())
    found = _trial(graph, after, rank)
    return Trial(after, found.new_cycles, found.new_upward, _total_cost(graph), _total_cost(after))


def _node(graph: Graph, name: str, profile: Profile) -> str:
    """The node a module name lands in: itself, the measured module holding it, or a new module."""
    if name in graph:
        return name
    found = target_module(name, set(graph), profile)
    in_split = name.split(".", maxsplit=1)[0] in profile.split and "." in name
    if found is not None and not (in_split and found.endswith(".__init__")):
        return found
    return _new_node(name, profile)


def _new_node(name: str, profile: Profile) -> str:
    """The node a module not built yet would be: its package, or its part of a split package."""
    parts = name.split(".")
    return ".".join(parts[:2] if parts[0] in profile.split else parts[:1])


def new_modules(graph: Graph, added: Iterable[tuple[str, str]]) -> list[str]:
    """The ends of the added imports the graph does not hold yet, sorted: modules not built yet."""
    return sorted({n for pair in added for n in pair if n not in graph})


def added_import(graph: Graph, spec: str, profile: Profile = CLEAN) -> tuple[str, str]:
    """The added import ``spec`` (C:D) as two nodes; refused when both ends are the same node."""
    first, second = (_node(graph, name, profile) for name in _pair(spec))
    if first == second:
        what = f"{spec!r} joins two parts of the node {first!r}, which is no import on the graph"
        raise SameNodeError(what)
    return first, second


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


@dataclass(frozen=True)
class Change:
    """A change asked for: ``kind`` (``cut`` or ``join``) on the pair ``spec`` (A:B).

    ``adds`` are the imports (each C:D) a cut puts in place of the one it removes.
    """

    kind: str
    spec: str
    adds: Sequence[str] = ()


def tried(read: Mapping[str, list[FileFacts]], change: Change, profile: Profile = CLEAN) -> dict[str, Any]:
    """Try ``change`` on the read tree, as numbers to print."""
    empty: dict[str, list[str]] = {a: [] for a in read}
    graph = graph_of(empty | _adjacency(import_edges(dict(read), profile)))
    first, second = _pair(change.spec)
    added = [added_import(graph, add, profile) for add in change.adds]
    fresh = new_modules(graph, added)
    ranked = _rank({**graph, **dict.fromkeys(fresh, frozenset())}, profile)
    found = _act(graph, change.kind, (first, second), added, ranked)
    return {
        "change": change.kind,
        "modules": [first, second],
        "added_imports": [list(e) for e in added],
        "new_modules": fresh,
        "propagation_cost_before": found.cost_before,
        "propagation_cost_after": found.cost_after,
        "new_cycles": [list(c) for c in found.new_cycles],
        "new_upward_imports": [list(e) for e in found.new_upward],
    }


def _act(
    graph: Graph, change: str, pair: tuple[str, str], added: list[tuple[str, str]], rank: Mapping[str, int]
) -> Trial:
    if change == "join":
        if added:
            what = "an added import goes with a cut only, not with a join"
            raise UnknownPartError(what)
        return join(graph, *pair, rank)
    return cut_and_add(graph, *pair, added, rank)


def _adjacency(edges: Iterable[tuple[str, str]]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for a, b in edges:
        out.setdefault(a, []).append(b)
    return out


def lines(result: Mapping[str, Any]) -> list[str]:
    """The trial's result as the lines ``dev-org quality --try-cut`` or ``--try-join`` prints."""
    first, second = result["modules"]
    out = [f"{result['change']} {first} -> {second} (tried on the graph; no file changed)"]
    out += [f"new module {m} (not built yet)" for m in result.get("new_modules", ())]
    out += [f"add {a} -> {b}" for a, b in result.get("added_imports", ())]
    if result["change"] == "cut":
        out.append(
            f"propagation cost: {result['propagation_cost_before']} -> {result['propagation_cost_after']}"
        )
    out += [f"new cycle: {' -> '.join(c)}" for c in result["new_cycles"]] or ["new cycles: none"]
    out += [f"new upward import: {a} -> {b}" for a, b in result["new_upward_imports"]]
    return out
