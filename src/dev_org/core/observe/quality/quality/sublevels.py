"""The natural sub-levels inside one layer, and its imports against the module map (issue #3006).

The layers order the whole tree, but inside one layer any module may import any
other. This module shows the inner order two ways. The sub-levels come from the
imports alone: a module that imports nothing in its layer is at 0, others one
above the highest they import, and a cycle shares one sub-level. The upward
imports are held against the order the profile takes from the module map; a
module the map does not place is named, never guessed at.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import TYPE_CHECKING, Any

from dev_org.core.observe.quality.quality import upward
from dev_org.core.observe.quality.quality.measure import cycles, derived_levels, module_of, target_module
from dev_org.core.observe.quality.quality.profile import CLEAN, Profile

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from dev_org.model.contracts.adapter_contracts.language import FileFacts, LanguageAdapter

SCHEMA = "dev-org.quality-sublevels.v1"
#: The layers whose sub-levels the Quality tab shows, as the approved draft of 22 December does.
SHOWN = ("core", "commands", "service")

_Files = list[tuple[str, "FileFacts"]]
_Named = list[tuple[str, "Path"]]
if TYPE_CHECKING:
    _Reader = Callable[[Path], FileFacts]


def layers_of(root: Path, *, adapter: LanguageAdapter, profile: Profile = CLEAN) -> list[str]:
    """The layers that hold a module of the tree at ``root``, by name."""
    return sorted({profile.layer_of(module_of(p.relative_to(root), profile)) for p in adapter.files(root)})


def show(root: Path, layer: str, *, adapter: LanguageAdapter, profile: Profile = CLEAN) -> dict[str, Any]:
    """The sub-levels of ``layer`` from the bottom up, and its imports that point up the map's order."""
    named = [(module_of(p.relative_to(root), profile), p) for p in adapter.files(root)]
    known = {module for module, _ in named}
    inside = {module for module in known if profile.layer_of(module) == layer}
    files = [(module, adapter.read(root, path)) for module, path in named if module in inside]
    place = {m: i for i, group in enumerate(profile.sublevels.get(layer, ())) for m in group if m in inside}
    return {
        "schema": SCHEMA,
        "layer": layer,
        "sublevels": _from_imports(files, known, inside, profile),
        "upward": _against_the_map(files, known, place, profile),
        "unplaced": sorted(inside - set(place)),
    }


def _inner_graph(files: _Files, known: set[str], inside: set[str], profile: Profile) -> dict[str, set[str]]:
    """Each module of the layer, and the other modules of the same layer it imports."""
    graph: dict[str, set[str]] = defaultdict(set)
    for module, facts in files:
        targets = {target_module(name, known, profile) for name in facts.imports or ()}
        graph[module] |= {t for t in targets if t in inside and t != module}
    return graph


def _levels(inside: set[str], graph: dict[str, set[str]]) -> list[list[str]]:
    found: dict[int, list[str]] = defaultdict(list)
    for module, level in sorted(derived_levels(inside, graph).items()):
        found[level].append(module)
    return [found[level] for level in sorted(found)]


def _from_imports(files: _Files, known: set[str], inside: set[str], profile: Profile) -> list[list[str]]:
    """The modules at each sub-level their imports give, the bottom one first."""
    return _levels(inside, _inner_graph(files, known, inside, profile))


def _layer_files(
    named: _Named, layer: str, read: _Reader, profile: Profile
) -> tuple[_Files, set[str], set[str]]:
    """The layer's files read, every module of the tree, and the layer's own modules."""
    known = {module for module, _ in named}
    inside = {module for module in known if profile.layer_of(module) == layer}
    return [(module, read(path)) for module, path in named if module in inside], known, inside


def _summary(named: _Named, layer: str, read: _Reader, profile: Profile) -> dict[str, Any]:
    """One layer as the Quality tab shows it: each sub-level's modules, the most used first."""
    files, known, inside = _layer_files(named, layer, read, profile)
    graph = _inner_graph(files, known, inside, profile)
    users = Counter(t for targets in graph.values() for t in targets)
    levels = [sorted(group, key=lambda m: (-users[m], m)) for group in _levels(inside, graph)]
    return {
        "layer": layer,
        "modules": len(inside),
        "edges": sum(len(targets) for targets in graph.values()),
        "cycles": cycles(graph),
        "levels": [
            {"level": n, "modules": group, "users": {m: users[m] for m in group}}
            for n, group in enumerate(levels)
        ],
    }


def for_the_tab(root: Path, *, adapter: LanguageAdapter, profile: Profile = CLEAN) -> list[dict[str, Any]]:
    """The sub-levels of each layer in ``SHOWN`` that holds a module, for the Quality tab (issue #3097)."""
    named = [(module_of(p.relative_to(root), profile), p) for p in adapter.files(root)]
    found = [_summary(named, layer, lambda path: adapter.read(root, path), profile) for layer in SHOWN]
    return [layer for layer in found if layer["modules"]]


def _against_the_map(
    files: _Files, known: set[str], place: dict[str, int], profile: Profile
) -> list[dict[str, Any]]:
    """Each import from a module the map places to one it places higher, by file and line."""

    def target(name: str) -> str | None:
        to = target_module(name, known, profile)
        return to if to in place else None

    layer = {module: f"sub-level {n}" for module, n in place.items()}
    placed = [(module, facts) for module, facts in files if module in place]
    return [e for module, facts in placed for e in upward.found_in(facts, module, target, layer, place)]


def upward_by_layer(
    root: Path, *, adapter: LanguageAdapter, profile: Profile = CLEAN
) -> dict[str, list[dict[str, Any]]]:
    """Each layer the profile orders inside, with its imports that point up that order (issue #3147)."""
    return {
        layer: show(root, layer, adapter=adapter, profile=profile)["upward"] for layer in profile.sublevels
    }


def rose(base: dict[str, list[dict[str, Any]]], head: dict[str, list[dict[str, Any]]]) -> list[str]:
    """One line per layer whose upward imports inside it grew, naming each new import to fix."""
    out = []
    for layer, now in sorted(head.items()):
        before = base.get(layer, [])
        if len(now) <= len(before):
            continue
        fixes = "; ".join(f"fix: {line}" for line in upward.new_imports(before, now))
        out.append(f"layer {layer}: upward sub-level imports rose from {len(before)} to {len(now)} ({fixes})")
    return out
