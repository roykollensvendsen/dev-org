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
from typing import TYPE_CHECKING, Any

from dev_org.core.quality import upward
from dev_org.core.quality.measure import cycles, derived_levels, module_of, target_module
from dev_org.core.quality.profile import CLEAN, Profile

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.agents.protocol import FileFacts, LanguageAdapter

SCHEMA = "dev-org.quality-sublevels.v1"

_Files = list[tuple[str, "FileFacts"]]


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
    graph = _inner_graph(files, known, inside, profile)
    return {
        "schema": SCHEMA,
        "layer": layer,
        "sublevels": _from_imports(graph, inside),
        **_inner_counts(graph, inside),
        "upward": _against_the_map(files, known, place, profile),
        "unplaced": sorted(inside - set(place)),
    }


def _inner_counts(graph: dict[str, set[str]], inside: set[str]) -> dict[str, Any]:
    """Each module's users inside the layer, the imports inside it, and its cycles."""
    return {
        "users": {m: sum(m in targets for targets in graph.values()) for m in sorted(inside)},
        "edges": sum(len(targets) for targets in graph.values()),
        "cycles": cycles(graph),
    }


def inner_orders(
    root: Path, layers: tuple[str, ...], *, adapter: LanguageAdapter, profile: Profile = CLEAN
) -> list[dict[str, Any]]:
    """What ``show`` finds for each of ``layers`` the tree holds, in the order given (issue #3097)."""
    held = set(layers_of(root, adapter=adapter, profile=profile))
    return [show(root, layer, adapter=adapter, profile=profile) for layer in layers if layer in held]


def _inner_graph(files: _Files, known: set[str], inside: set[str], profile: Profile) -> dict[str, set[str]]:
    """Each module of the layer and the other modules of the layer it imports."""
    graph: dict[str, set[str]] = defaultdict(set)
    for module, facts in files:
        targets = {target_module(name, known, profile) for name in facts.imports or ()}
        graph[module] |= {t for t in targets if t in inside and t != module}
    return graph


def _from_imports(graph: dict[str, set[str]], inside: set[str]) -> list[list[str]]:
    """The modules at each sub-level their imports give, the bottom one first."""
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
