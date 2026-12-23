"""The natural sub-levels inside one layer, and its imports against the module map (issue #3006).

The layers order the whole tree, but inside one layer any module may import any
other. This module shows the inner order two ways. The sub-levels come from the
imports alone: a module that imports nothing in its layer is at 0, others one
above the highest they import, and a cycle shares one sub-level. The upward
imports are held against the order the profile takes from the module map; a
module the map does not place is named, never guessed at.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from dev_org.core.quality import upward
from dev_org.core.quality.measure import cycles, derived_levels, module_of, target_module
from dev_org.core.quality.profile import CLEAN, Profile

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.agents.protocol import FileFacts, LanguageAdapter

SCHEMA = "dev-org.quality-sublevels.v1"

_Files = list[tuple[str, "FileFacts"]]
_Named = list[tuple[str, "Path"]]


def layers_of(root: Path, *, adapter: LanguageAdapter, profile: Profile = CLEAN) -> list[str]:
    """The layers that hold a module of the tree at ``root``, by name."""
    return sorted({profile.layer_of(module_of(p.relative_to(root), profile)) for p in adapter.files(root)})


#: The big layers the Quality tab shows the sub-levels of, bottom up across the whole tree.
TABBED_LAYERS = ("core", "commands", "service")


@dataclass
class _Tree:
    """What every tabbed layer shares: the tree's files and the layer map that places them."""

    root: Path
    adapter: LanguageAdapter
    profile: Profile
    named: _Named
    known: set[str]


def document(
    root: Path, *, adapter: LanguageAdapter, profile: Profile = CLEAN, layers: tuple[str, ...] = TABBED_LAYERS
) -> list[dict[str, Any]]:
    """Each of ``layers`` with its sub-levels, as the Quality tab draws them, from the measure.

    A module that imports nothing else in the layer is at 0, others sit one
    above the highest they import, and a cycle shares one sub-level. Each
    level lists its modules most imported first, with how many modules in the
    layer import each. This is the one place the sub-levels are worked out;
    the view only reads what this returns.
    """
    named = [(module_of(p.relative_to(root), profile), p) for p in adapter.files(root)]
    tree = _Tree(root, adapter, profile, named, {module for module, _ in named})
    return [_layer_document(layer, tree) for layer in layers]


def _layer_document(layer: str, tree: _Tree) -> dict[str, Any]:
    """One layer's sub-levels: its modules, internal imports, cycles and the levels of them."""
    inside = {module for module in tree.known if tree.profile.layer_of(module) == layer}
    files = [(module, tree.adapter.read(tree.root, path)) for module, path in tree.named if module in inside]
    graph, users = _imports(files, tree.known, inside, tree.profile)
    return {
        "layer": layer,
        "modules": len(inside),
        "edges": sum(len(targets) for targets in graph.values()),
        "cycles": [c for c in cycles(graph) if len(c) > 1],
        "levels": _groups(inside, graph, users),
    }


def _imports(
    files: _Files, known: set[str], inside: set[str], profile: Profile
) -> tuple[dict[str, set[str]], dict[str, int]]:
    """The layer's import graph, and how many of its modules import each of them."""
    graph: dict[str, set[str]] = defaultdict(set)
    users: dict[str, int] = defaultdict(int)
    for module, facts in files:
        for name in facts.imports or ():
            to = target_module(name, known, profile)
            if to in inside and to != module:
                graph[module].add(to)
                users[to] += 1
    return graph, users


def _groups(inside: set[str], graph: dict[str, set[str]], users: dict[str, int]) -> list[dict[str, Any]]:
    """Each sub-level bottom up, its modules most imported first, with their counts."""
    found: dict[int, list[str]] = defaultdict(list)
    for module, level in sorted(derived_levels(inside, graph).items()):
        found[level].append(module)
    return [
        {"level": n, "modules": sorted(ms, key=lambda m: (-users[m], m)), "users": {m: users[m] for m in ms}}
        for n, ms in sorted(found.items())
    ]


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


def _from_imports(files: _Files, known: set[str], inside: set[str], profile: Profile) -> list[list[str]]:
    """The modules at each sub-level their imports give, the bottom one first."""
    graph: dict[str, set[str]] = defaultdict(set)
    for module, facts in files:
        targets = {target_module(name, known, profile) for name in facts.imports or ()}
        graph[module] |= {t for t in targets if t in inside and t != module}
    found: dict[int, list[str]] = defaultdict(list)
    for module, level in sorted(derived_levels(inside, graph).items()):
        found[level].append(module)
    return [found[level] for level in sorted(found)]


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
