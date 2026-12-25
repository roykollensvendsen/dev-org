"""The import edges whose removal alone lowers the propagation cost most (issue #4205).

Propagation cost (:mod:`propagation`) is the mean share of all modules a module
depends on. Removing one import edge from importer A to imported B can only
shrink what A and the modules that reach A depend on, so the gain of an edge is
worked out for those modules alone. Each edge carries the names that cross it
and the files that import them, so a cleanup can say what to move.

Reach is kept as a bit set per module, settled to its least fixed point, so an
import cycle is handled as well as a tree.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from dev_org.core.quality.measure import derived_levels, module_of, target_module
from dev_org.core.quality.profile import CLEAN, Profile

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from dev_org.core.adapter_contracts.language import FileFacts, LanguageAdapter

#: The schema of the document ``dev-org quality --edges N --json`` prints.
SCHEMA = "dev-org.quality-edges.v1"

_Succ = dict[str, set[str]]


@dataclass
class Crossing:
    """What crosses one import edge: the names, the files that import them, and the files that hold them."""

    names: set[str] = field(default_factory=set)
    files: set[str] = field(default_factory=set)
    to_files: set[str] = field(default_factory=set)


def crossing_name(name: str, target: str) -> str:
    """The part of a dotted import name inside its module, or the name when it is the module."""
    prefix = target.removesuffix(".__init__") + "."
    return name.removeprefix(prefix) if name.startswith(prefix) else name


def _dotted(path: str) -> str:
    return path.removesuffix(".py").replace("/", ".").removesuffix(".__init__")


def holder(name: str, paths: Iterable[str]) -> str | None:
    """The file of ``paths`` a dotted import name comes from: the longest whose dotted form it starts with."""
    found = [p for p in paths if name == _dotted(p) or name.startswith(_dotted(p) + ".")]
    return max(found, key=lambda p: len(_dotted(p)), default=None)


def crossings(
    read: Mapping[str, list[FileFacts]], profile: Profile = CLEAN
) -> dict[tuple[str, str], Crossing]:
    """Each import edge between the modules of ``read``, with what crosses it."""
    known = set(read)
    paths = {mod: [facts.path for facts in items] for mod, items in read.items()}
    found: dict[tuple[str, str], Crossing] = defaultdict(Crossing)
    for mod, items in read.items():
        for facts in items:
            for name in facts.imports or ():
                target = target_module(name, known, profile)
                if target and target != mod:
                    _add(found[(mod, target)], name, facts.path, paths[target])
    return dict(found)


def _add(edge: Crossing, name: str, importer: str, target_paths: list[str]) -> None:
    edge.files.add(importer)
    target = holder(name, target_paths)
    edge.names.add(crossing_name(name, _dotted(target)) if target else name)
    if target:
        edge.to_files.add(target)


def _settle(bits: dict[str, int], succ: _Succ, nodes: list[str], index: dict[str, int]) -> None:
    """Grow the reach of ``nodes`` until it stops changing; the others' reach is held fixed."""
    changed = True
    while changed:
        changed = False
        for mod in nodes:
            new = 0
            for nxt in succ.get(mod, ()):
                new |= (1 << index[nxt]) | bits[nxt]
            new &= ~(1 << index[mod])
            if new != bits[mod]:
                bits[mod], changed = new, True


def _ancestors(start: str, preds: _Succ) -> set[str]:
    """``start`` and every module that depends on it, directly or not."""
    seen, stack = {start}, [start]
    while stack:
        for prev in preds.get(stack.pop(), ()):
            if prev not in seen:
                seen.add(prev)
                stack.append(prev)
    return seen


@dataclass
class _Graph:
    succ: _Succ
    modules: list[str]
    index: dict[str, int]
    preds: _Succ
    bits: dict[str, int]

    @classmethod
    def of(cls, edges: Iterable[tuple[str, str]], modules: Iterable[str]) -> _Graph:
        succ: _Succ = defaultdict(set)
        preds: _Succ = defaultdict(set)
        for a, b in edges:
            succ[a].add(b)
            preds[b].add(a)
        names = sorted(set(modules) | set(succ) | set(preds))
        levels = derived_levels(set(names), succ)
        order = sorted(names, key=lambda m: (levels.get(m, 0), m))
        graph = cls(succ, order, {m: i for i, m in enumerate(order)}, preds, dict.fromkeys(order, 0))
        _settle(graph.bits, succ, order, graph.index)
        return graph

    def gain(self, a: str, b: str) -> float:
        """How many points the propagation cost falls when the edge from ``a`` to ``b`` alone goes."""
        moved = _ancestors(a, self.preds)
        nodes = [m for m in self.modules if m in moved]
        trial = {**self.bits, **dict.fromkeys(nodes, 0)}
        _settle(trial, {**self.succ, a: self.succ[a] - {b}}, nodes, self.index)
        lost = sum(self.bits[m].bit_count() - trial[m].bit_count() for m in nodes)
        return 100 * lost / len(self.modules) ** 2


def ranked(
    found: Mapping[tuple[str, str], Crossing], modules: Iterable[str], count: int
) -> list[dict[str, Any]]:
    """The ``count`` edges of ``found`` whose removal alone lowers the propagation cost most."""
    graph = _Graph.of(found, modules)
    rows = [_row(edge, graph.gain(*edge), crossed) for edge, crossed in found.items()]
    rows.sort(key=lambda r: (-r["gain"], r["from"], r["to"]))
    return rows[: max(count, 0)]


def _row(edge: tuple[str, str], gain: float, crossed: Crossing) -> dict[str, Any]:
    return {
        "gain": round(gain, 2),
        "from": edge[0],
        "to": edge[1],
        "names": sorted(crossed.names),
        "files": sorted(crossed.files),
        "to_files": sorted(crossed.to_files),
    }


def costliest(
    root: Path, count: int, *, adapter: LanguageAdapter, profile: Profile = CLEAN
) -> list[dict[str, Any]]:
    """The ``count`` costliest import edges of the tree at ``root``, most gain first."""
    read: dict[str, list[FileFacts]] = defaultdict(list)
    for path in adapter.files(root):
        read[module_of(path.relative_to(root), profile)].append(adapter.read(root, path))
    return ranked(crossings(read, profile), read, count)


def edge_line(row: Mapping[str, Any]) -> str:
    """One edge as ``dev-org quality --edges`` prints it: gain, importer, imported and the names."""
    return f"{row['gain']:>5.2f}  {row['from']} -> {row['to']}  {', '.join(row['names'])}"
