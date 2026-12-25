"""Code quality of a source tree, per module, per layer and for the system (issue #1609).

The method follows the Quality tab demo the owner approved (epic #1608):
cyclomatic complexity per function, file and function size, the import graph
between modules, each module's layer and rank, cycles between modules, and
line and branch coverage when a coverage.py JSON report exists. Every record
carries its measures and a letter grade A to E.

The facts come from a language adapter (``LanguageAdapter``) and the layers,
limits and grade cuts from a quality profile (ADR-DEV-040, issue #1686). A
measure the adapter cannot give is ``None``, never 0, and its grade is left
out of the overall grade.

The history is a JSON-lines file with one record per main commit: appending
the same commit twice keeps the first. Next to it a documents folder keeps the
whole document of each recorded commit, so a reader such as the Quality tab
never has to measure again (issue #1736).
"""

from __future__ import annotations

import json
import operator
import statistics
import subprocess
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from dev_org.core.quality import functions as worst_functions
from dev_org.core.quality import paths as layer_paths
from dev_org.core.quality import propagation, shortcuts, stability
from dev_org.core.quality import upward as upward_import
from dev_org.core.quality.profile import CLEAN, Profile
from dev_org.core.runner import _git as runner_git
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from dev_org.core.adapter_contracts.language import FileFacts, LanguageAdapter

SCHEMA = "dev-org.quality.v1"


def module_of(rel: Path, profile: Profile = CLEAN) -> str:
    """The module a file belongs to: a top-level package or file; in a split folder, its file or folder."""
    parts = rel.with_suffix("").parts
    if parts[0] in profile.split and len(parts) > 1:
        return f"{parts[0]}.{parts[1]}"
    return parts[0]


def grade(value: float, cuts: tuple[float, ...], *, higher_better: bool = False) -> str:
    """The letter A to E: A when ``value`` passes the first cut, E when it passes none."""
    for letter, cut in zip("ABCD", cuts, strict=True):
        if (value >= cut) if higher_better else (value <= cut):
            return letter
    return "E"


def target_module(name: str, known: set[str], profile: Profile = CLEAN) -> str | None:
    """The measured module a dotted import name (root package left off) lands in, or None outside."""
    parts = name.split(".")
    if parts[0] in profile.split:
        inner = f"{parts[0]}.{parts[1]}" if len(parts) > 1 else ""
        if inner in known:
            return inner
        return f"{parts[0]}.__init__" if f"{parts[0]}.__init__" in known else None
    return parts[0] if parts[0] in known else None


def cycles(graph: dict[str, set[str]]) -> list[list[str]]:
    """The groups of two or more modules that import each other round (Tarjan, iterative)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    out: list[list[str]] = []

    def visit(root: str) -> None:
        work = [(root, iter(sorted(graph.get(root, ()))))]
        index[root] = low[root] = len(index)
        stack.append(root)
        while work:
            node, children = work[-1]
            child = next(children, None)
            if child is None:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[node])
                if low[node] == index[node]:
                    _pop_component(node, stack, out)
            elif child not in index:
                index[child] = low[child] = len(index)
                stack.append(child)
                work.append((child, iter(sorted(graph.get(child, ())))))
            elif child in stack:
                low[node] = min(low[node], index[child])

    for root in sorted(graph):
        if root not in index:
            visit(root)
    return sorted(out)


def _pop_component(node: str, stack: list[str], out: list[list[str]]) -> None:
    comp = []
    while True:
        member = stack.pop()
        comp.append(member)
        if member == node:
            break
    if len(comp) > 1:
        out.append(sorted(comp))


def derived_levels(modules: set[str], graph: dict[str, set[str]]) -> dict[str, int]:
    """Each module's level worked out from the imports: what imports nothing is 0, others one above.

    Modules in one cycle share a level, so the levels always form an order.
    """
    group = {m: m for m in modules}
    for comp in cycles(graph):
        group |= dict.fromkeys(comp, comp[0])
    down: dict[str, set[str]] = defaultdict(set)
    for a, targets in graph.items():
        down[group[a]] |= {group[t] for t in targets} - {group[a]}
    level: dict[str, int] = {}
    for start in sorted(set(group.values())):
        _level_from(start, down, level)
    return {m: level[group[m]] for m in modules}


def _level_from(start: str, down: dict[str, set[str]], level: dict[str, int]) -> None:
    """Fill ``level`` for ``start`` and all it reaches: one above the highest it imports."""
    work = [start]
    while work:
        node = work[-1]
        pending = [t for t in down[node] if t not in level]
        if pending:
            work.extend(pending)
            continue
        work.pop()
        level[node] = 1 + max((level[t] for t in down[node]), default=-1)


@dataclass
class _Tally:
    """What one module or layer adds up to while files are read."""

    limits: dict[str, int]
    files: int = 0
    lines: int = 0
    big_files: int = 0
    big_lines: int = 0
    long: int = 0
    cc: list[int] = field(default_factory=list)
    stmts: int = 0
    covered: int = 0
    branches: int = 0
    branches_cov: int = 0
    cov_files: int = 0
    unmeasured: set[str] = field(default_factory=set)
    #: ``path:function`` and complexity of each function over the complexity limit.
    complex: list[tuple[str, int]] = field(default_factory=list)

    def add(self, other: _Tally) -> None:
        for name in ("files", "lines", "big_files", "big_lines", "long", "stmts", "covered", "branches"):
            setattr(self, name, getattr(self, name) + getattr(other, name))
        self.branches_cov += other.branches_cov
        self.cov_files += other.cov_files
        self.cc += other.cc
        self.unmeasured |= other.unmeasured

    def coverage(self) -> float | None:
        total = self.stmts + self.branches
        if not total or not self.cov_files:
            return None
        return round(100 * (self.covered + self.branches_cov) / total, 1)

    def read(self, facts: FileFacts) -> None:
        self.files += 1
        self.lines += facts.lines
        if facts.lines > self.limits["big_file"]:
            self.big_files += 1
            self.big_lines += facts.lines
        if facts.functions is None or any(f.complexity is None for f in facts.functions):
            self.unmeasured.add("functions")
        else:
            self._read_functions(facts)
        if facts.imports is None:
            self.unmeasured.add("imports")

    def _read_functions(self, facts: FileFacts) -> None:
        for func in facts.functions or ():
            cc = func.complexity or 0
            self.cc.append(cc)
            self.long += func.lines > self.limits["long_function"]
            if cc > self.limits["complex"]:
                self.complex.append((f"{facts.path}:{func.name}", cc))


def _coverage_of(path: Path, cov: dict[str, Any] | None) -> dict[str, Any] | None:
    if cov is None:
        return None
    for key in (str(path), str(path.resolve())):
        if key in cov:
            return dict(cov[key]["summary"])
    return next((dict(v["summary"]) for k, v in cov.items() if str(path).endswith(k)), None)


def _read_coverage(path: Path, tally: _Tally, cov: dict[str, Any] | None) -> None:
    summary = _coverage_of(path, cov)
    if summary:
        tally.stmts += summary.get("num_statements", 0)
        tally.covered += summary.get("covered_lines", 0)
        tally.branches += summary.get("num_branches", 0)
        tally.branches_cov += summary.get("covered_branches", 0)
        tally.cov_files += 1


def _cc_measures(tally: _Tally) -> dict[str, Any]:
    cc, limit = tally.cc, tally.limits["complex"]
    if "functions" in tally.unmeasured:
        names = ("functions", "cc_mean", "cc_max", "over_10", "over_20", "functions_over_80")
        return dict.fromkeys(names)
    return {
        "functions": len(cc),
        "cc_mean": round(statistics.mean(cc), 2) if cc else 0,
        "cc_max": max(cc, default=0),
        "over_10": sum(c > limit for c in cc),
        "over_20": sum(c > 2 * limit for c in cc),
        "functions_over_80": tally.long,
    }


def _coupling_grade(points: int | None, profile: Profile) -> str | None:
    return None if points is None else grade(points, profile.cuts["coupling"])


def _grades(
    tally: _Tally, coupling: str | None, profile: Profile
) -> tuple[dict[str, str | None], str | None]:
    cuts = profile.cuts
    cov = tally.coverage()
    grades: dict[str, str | None] = {"complexity": None, "coupling": None, "coverage": None}
    if "functions" not in tally.unmeasured:
        share = 100 * sum(c > tally.limits["complex"] for c in tally.cc) / max(len(tally.cc), 1)
        grades["complexity"] = grade(share, cuts["complexity"])
    grades["coupling"] = coupling
    if cov is not None:
        grades["coverage"] = grade(cov, cuts["coverage"], higher_better=True)
    grades["size"] = grade(100 * tally.big_lines / max(tally.lines, 1), cuts["size"])
    letters = ["ABCDE".index(v) for k, v in grades.items() if v and k in profile.overall]
    overall = "ABCDE"[min(4, int(statistics.mean(letters) + 0.5))] if letters else None
    return grades, overall


def _complex(tally: _Tally) -> dict[str, list[dict[str, Any]]]:
    """The functions behind ``over_10`` and ``over_20``, so a refusal can name them (issue #2045)."""
    if "functions" in tally.unmeasured:
        return {}
    limit = tally.limits["complex"]
    return {
        name: [{"function": f, "complexity": c} for f, c in tally.complex if c > bound]
        for name, bound in (("over_10", limit), ("over_20", 2 * limit))
    }


def _record(tally: _Tally, coupling: str | None, extra: dict[str, Any], profile: Profile) -> dict[str, Any]:
    grades, overall = _grades(tally, coupling, profile)
    return {
        **extra,
        "files": tally.files,
        "lines": tally.lines,
        **_cc_measures(tally),
        "files_over_800": tally.big_files,
        "lines_in_big_files": tally.big_lines,
        "coverage": tally.coverage(),
        "grades": grades,
        "grade": overall,
    }


@dataclass
class _Graph:
    edges: dict[tuple[str, str], int] = field(default_factory=lambda: defaultdict(int))

    def adjacency(self) -> dict[str, set[str]]:
        graph: dict[str, set[str]] = defaultdict(set)
        for a, b in self.edges:
            graph[a].add(b)
        return graph

    def upward(self, rank: dict[str, int]) -> dict[str, int]:
        """Imports per module that point to a module of higher rank."""
        out: dict[str, int] = defaultdict(int)
        for (a, b), n in self.edges.items():
            if rank[b] > rank[a]:
                out[a] += n
        return out


@dataclass
class _Placement:
    """Each module's layer and each layer's rank, from the profile or the imports."""

    layer: dict[str, str]
    ranks: dict[str, int]

    def rank(self) -> dict[str, int]:
        return {m: self.ranks[layer] for m, layer in self.layer.items()}


def _place(modules: set[str], graph: dict[str, set[str]], profile: Profile) -> _Placement:
    if profile.has_layers() and profile.names_any(modules):
        return _Placement({m: profile.layer_of(m) for m in modules}, profile.ranks)
    levels = derived_levels(modules, graph)
    return _Placement(
        {m: f"level {n}" for m, n in levels.items()}, {f"level {n}": n for n in set(levels.values())}
    )


def measure(
    root: Path,
    coverage: dict[str, Any] | None = None,
    *,
    adapter: LanguageAdapter,
    profile: Profile = CLEAN,
    changes: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """Measure the tree at ``root`` with ``adapter``; ``coverage`` is coverage.py's ``files`` map.

    ``changes`` is each module's commits on main in the counted days; the coupling
    grade counts a zone-of-pain module only when it changes (issue #3652).
    """
    tallies: dict[str, _Tally] = {}
    read: dict[str, list[FileFacts]] = defaultdict(list)
    for path in adapter.files(root):
        facts = adapter.read(root, path)
        mod = module_of(path.relative_to(root), profile)
        tally = tallies.setdefault(mod, _Tally(profile.limits))
        tally.read(facts)
        _read_coverage(path, tally, coverage)
        read[mod].append(facts)
    graph = _Graph(import_edges(read, profile))
    doc = _document(tallies, graph, profile, read, changes)
    return {**doc, "adapter": adapter.name, "profile": {"name": profile.name, "version": profile.version}}


def import_edges(read: dict[str, list[FileFacts]], profile: Profile = CLEAN) -> dict[tuple[str, str], int]:
    """The import graph between the modules of ``read``: imports per (importer, imported) pair."""
    known = set(read)
    edges: dict[tuple[str, str], int] = defaultdict(int)
    for mod, items in read.items():
        for name in (n for facts in items for n in facts.imports or ()):
            target = target_module(name, known, profile)
            if target and target != mod:
                edges[(mod, target)] += 1
    return edges


def _document(
    tallies: dict[str, _Tally],
    graph: _Graph,
    profile: Profile,
    read: dict[str, list[FileFacts]],
    changes: Mapping[str, int] | None,
) -> dict[str, Any]:
    adjacency = graph.adjacency()
    place = _place(set(tallies), adjacency, profile)
    held = _stability(tallies, graph, read, changes)
    module_cycles = cycles(adjacency)
    in_cycle = {m for c in module_cycles for m in c}
    upward = graph.upward(place.rank())
    named = _upward_lines(read, set(tallies), place, profile)
    skips = _shortcut_lines(read, tallies, place, profile)
    reach = propagation.reach(adjacency, tallies)
    shown = propagation.measured(reach, _blind(tallies))
    fan_in: dict[str, int] = defaultdict(int)
    for targets in adjacency.values():
        for t in targets:
            fan_in[t] += 1
    modules = []
    for name, tally in sorted(tallies.items()):
        blind = "imports" in tally.unmeasured
        extra = {
            "module": name,
            "layer": place.layer[name],
            "fan_in": fan_in[name],
            "fan_out": None if blind else len(adjacency.get(name, ())),
            "upward_imports": None if blind else upward[name],
            upward_import.FIELD: None if blind else named[name],
            shortcuts.FIELD: skips[name],
            shortcuts.COUNT: shortcuts.count({name: skips[name]}),
            "in_cycle": name in in_cycle,
            propagation.REACH: shown[name],
            **held[name].record(),
            "complex": _complex(tally),
        }
        coupling = None if blind else upward[name] + (name in in_cycle) + held[name].weight()
        modules.append(_record(tally, _coupling_grade(coupling, profile), extra, profile))
    links = _Links(upward, in_cycle, held, reach)
    system = _system(tallies, links, module_cycles, profile) | {shortcuts.COUNT: shortcuts.count(skips)}
    return {
        "schema": SCHEMA,
        "modules": modules,
        "layers": _layers(tallies, links, place, profile),
        "system": system,
        "sdp": stability.breaks(held),
        layer_paths.FIELD: _path_breaks(graph, place, profile),
        **worst_functions.worst(read),
        **_layer_imports(graph, place),
    }


def _upward_lines(
    read: dict[str, list[FileFacts]], known: set[str], place: _Placement, profile: Profile
) -> dict[str, list[dict[str, Any]]]:
    """Each module's upward imports by file and line, the ones ``upward_imports`` counts (issue #2509)."""
    rank = place.rank()

    def target(name: str) -> str | None:
        return target_module(name, known, profile)

    def of(mod: str) -> list[dict[str, Any]]:
        found = upward_import.found_in
        return [e for f in read.get(mod, []) for e in found(f, mod, target, place.layer, rank)]

    return {mod: of(mod) for mod in known}


def _shortcut_lines(
    read: dict[str, list[FileFacts]], tallies: dict[str, _Tally], place: _Placement, profile: Profile
) -> dict[str, list[dict[str, Any]] | None]:
    """Each module's imports from an interface into an adapter, by file and line (issue #3420)."""
    known = set(tallies)

    def target(name: str) -> str | None:
        return target_module(name, known, profile)

    def of(mod: str) -> list[dict[str, Any]] | None:
        if "imports" in tallies[mod].unmeasured:
            return None
        return [e for f in read.get(mod, []) for e in shortcuts.found_in(f, mod, target, place.layer)]

    return {mod: of(mod) for mod in known}


def _path_breaks(graph: _Graph, place: _Placement, profile: Profile) -> list[dict[str, Any]] | None:
    """The imports that break the profile's allowed paths; none when the layers came from imports."""
    rules = profile.paths if place.ranks is profile.ranks else {}
    return layer_paths.found(graph.edges, place.layer, rules)


def _layer_imports(graph: _Graph, place: _Placement) -> dict[str, list[dict[str, Any]]]:
    """Imports between layers, and the module pairs that import up the layers (issue #1700)."""
    by_layer: dict[tuple[str, str], int] = defaultdict(int)
    upward = []
    rank = place.rank()
    for (a, b), n in sorted(graph.edges.items()):
        if place.layer[a] != place.layer[b]:
            by_layer[(place.layer[a], place.layer[b])] += n
        if rank[b] > rank[a]:
            upward.append({"from": a, "to": b, "imports": n})
    edges = [{"from": a, "to": b, "imports": n} for (a, b), n in sorted(by_layer.items())]
    return {"layer_edges": edges, "upward": upward}


def _stability(
    tallies: dict[str, _Tally],
    graph: _Graph,
    read: dict[str, list[FileFacts]],
    changes: Mapping[str, int] | None,
) -> dict[str, stability.Stability]:
    """Each module's stability, abstractness and SDP breaks (issue #2085)."""
    files = {n: read.get(n, []) for n in tallies}
    return stability.measure(files, graph.adjacency(), graph.edges, _blind(tallies), changes)


def _blind(tallies: dict[str, _Tally]) -> set[str]:
    """The modules whose imports the adapter could not read."""
    return {n for n, t in tallies.items() if "imports" in t.unmeasured}


@dataclass
class _Links:
    """What the imports say about each module: upward imports, cycles, and stability."""

    upward: dict[str, int]
    in_cycle: set[str]
    held: dict[str, stability.Stability]
    reach: dict[str, int]


def _layers(
    tallies: dict[str, _Tally], links: _Links, place: _Placement, profile: Profile
) -> list[dict[str, Any]]:
    out = []
    for layer in sorted(place.ranks, key=lambda x: (place.ranks[x], x)):
        names = [n for n in sorted(tallies) if place.layer[n] == layer]
        if not names:
            continue
        tally = _Tally(profile.limits)
        for name in names:
            tally.add(tallies[name])
        extra: dict[str, Any] = {"layer": layer, "rank": place.ranks[layer], "modules": len(names)}
        extra |= _layer_links(names, links)
        total = extra.pop("_coupling")
        coupling = None if "imports" in tally.unmeasured else total
        cost = propagation.cost((links.reach[n] for n in names), len(tallies))
        extra[propagation.COST] = None if coupling is None else cost
        out.append(_record(tally, _coupling_grade(coupling, profile), extra, profile))
    return out


def _layer_links(names: list[str], links: _Links) -> dict[str, Any]:
    """A layer's upward imports, cycles, zone of pain, SDP breaks and noqa, and its coupling sum."""
    ups = sum(links.upward[n] for n in names)
    cyc = sum(n in links.in_cycle for n in names)
    pain = sum(links.held[n].in_pain for n in names)
    painful = sum(links.held[n].painful for n in names)
    sdp = sum(links.held[n].sdp_clear for n in names)
    deps = sum(links.held[n].dependencies for n in names)
    return {
        "upward_imports": ups,
        "modules_in_cycles": cyc,
        "in_pain": pain,
        "sdp_clear": sdp,
        "noqa": _total(links.held[n].noqa for n in names),
        "_coupling": ups + cyc + painful + stability.sdp_points(sdp, deps),
    }


def _system(
    tallies: dict[str, _Tally], links: _Links, module_cycles: list[list[str]], profile: Profile
) -> dict[str, Any]:
    tally = _Tally(profile.limits)
    for item in tallies.values():
        tally.add(item)
    held, cyc = links.held, len(links.in_cycle)
    ups = sum(links.upward.values())
    pain = sorted(n for n, s in held.items() if s.in_pain)
    sdp = sum(s.sdp_clear for s in held.values())
    extra: dict[str, Any] = {"modules": len(tallies), "upward_imports": ups, "modules_in_cycles": cyc}
    extra |= {"zone_of_pain": pain, "sdp_clear": sdp}
    extra["sdp_breaks"] = sum(s.sdp_violations or 0 for s in held.values())
    extra["noqa"] = _total(s.noqa for s in held.values())
    deps = sum(s.dependencies for s in held.values())
    # the score before issue #4150, kept beside the new grade so the history can be compared
    extra["coupling_points"] = ups + cyc + len(pain) + stability.sdp_points(sdp, deps)
    extra["painful_coupling_points"] = _painful_points(extra["coupling_points"], held)
    extra[propagation.COST] = propagation.cost(links.reach.values(), len(tallies))
    if "imports" in tally.unmeasured:
        extra |= {"coupling_points": None, "painful_coupling_points": None, propagation.COST: None}
    coupling = _propagation_grade(extra[propagation.COST], ups + cyc, profile)
    return _record(tally, coupling, {**extra, "module_cycles": module_cycles}, profile)


def _painful_points(points: int, held: dict[str, stability.Stability]) -> int:
    """The sum with only changing modules in the zone, as modules and layers count it (issue #3652)."""
    return points - sum(s.in_pain for s in held.values()) + sum(s.painful for s in held.values())


def _propagation_grade(cost: float | None, breaks: int, profile: Profile) -> str | None:
    """The system's coupling letter from its propagation cost, capped at D by ``breaks`` (issue #4150)."""
    if cost is None:
        return None
    return propagation.capped(grade(cost, profile.cuts["propagation"]), breaks)


def _total(counts: Iterable[int | None]) -> int | None:
    """The sum of counts, or None when any of them was not counted."""
    items = list(counts)
    return None if any(n is None for n in items) else sum(n or 0 for n in items)


#: The module measures that may fall but never rise (issue #1651, acceptance A87).
RATCHET_MEASURES = ("over_10", "over_20", "files_over_800", "upward_imports", "in_cycle", shortcuts.COUNT)
#: The ratchet measures whose rise is imports to fix, each with the module record's field listing them.
_IMPORT_LISTS = {"upward_imports": upward_import.FIELD, shortcuts.COUNT: shortcuts.FIELD}


def worsenings(
    base: dict[str, Any], head: dict[str, Any], moved: dict[str, str] | None = None
) -> list[tuple[str, str, int, int]]:
    """(module, measure, old, new) for each ratchet measure that rose from ``base`` to ``head``.

    Both are :func:`measure` documents. A module absent from ``base`` is new
    and sets its own bar, so it never counts as worse; a measure not measured
    on either side is left out. ``moved`` maps a module of ``base`` to the
    module of ``head`` its files moved into: when the old module is gone from
    ``head``, its counts join the bar of the module that took them in, so
    gathering files into a folder is not a worsening (PR #2038).
    """
    before = _bars(base, head, moved or {})
    found = []
    for mod in head["modules"]:
        old = before.get(mod["module"])
        if old is None:
            continue
        for name in RATCHET_MEASURES:
            if old[name] is None or mod.get(name) is None:
                continue
            was, now = int(old[name]), int(mod[name])
            if now > was:
                found.append((mod["module"], name, was, now))
    return found


def _bars(base: dict[str, Any], head: dict[str, Any], moved: dict[str, str]) -> dict[str, dict[str, Any]]:
    """Each module's ratchet bar from ``base``, with the counts of modules gone into another added."""
    bars = {m["module"]: {n: m.get(n) for n in RATCHET_MEASURES} for m in base["modules"]}
    present = {m["module"] for m in head["modules"]}
    for gone, into in moved.items():
        if gone not in present and gone != into and gone in bars:
            _fold(bars.pop(gone), bars.setdefault(into, dict.fromkeys(RATCHET_MEASURES, 0)))
    return bars


def _fold(old: dict[str, Any], bar: dict[str, Any]) -> None:
    """Add ``old``'s counts to ``bar``; a cycle is a flag, so it joins as the larger of the two."""
    for name in RATCHET_MEASURES:
        if old[name] is not None and bar[name] is not None:
            join = max if name == "in_cycle" else operator.add
            bar[name] = join(int(bar[name]), int(old[name]))


def causes(
    base: dict[str, Any], head: dict[str, Any], mod: str, name: str, moved: dict[str, str] | None = None
) -> list[str]:
    """The functions of ``head``'s ``mod`` that made ``name`` rise: new ones, or with a changed complexity.

    A function counts as held from ``base`` when a function of the same name
    and complexity was over the bar in ``mod`` or in a module that moved into
    it, so a moved file names none of its functions (issue #2045).
    """
    held = {_key(e) for e in _functions(base, _sources(head, mod, moved or {}), name)}
    return [
        f"{e['function']} ({e['complexity']})" for e in _functions(head, {mod}, name) if _key(e) not in held
    ]


def _sources(head: dict[str, Any], mod: str, moved: dict[str, str]) -> set[str]:
    """``mod`` and the modules gone from ``head`` whose files moved into it."""
    present = {m["module"] for m in head["modules"]}
    return {mod} | {g for g, into in moved.items() if into == mod and g not in present}


def _functions(doc: dict[str, Any], modules: set[str], name: str) -> list[dict[str, Any]]:
    """The functions behind ``name`` in ``modules`` of ``doc``."""
    return [e for m in doc["modules"] if m["module"] in modules for e in _entries(m, name)]


def _entries(module: dict[str, Any], name: str) -> list[dict[str, Any]]:
    """A module record's functions behind ``name``; a document from before issue #2045 has none."""
    return list(module.get("complex", {}).get(name, []))


def _key(entry: dict[str, Any]) -> tuple[str, int]:
    return _bare(entry["function"]), int(entry["complexity"])


def _bare(label: str) -> str:
    """The function's name from a ``path:function`` label, so a moved file keeps its functions."""
    return label.rsplit(":", 1)[-1]


def describe(base: dict[str, Any], head: dict[str, Any], moved: dict[str, str] | None = None) -> str:
    """One line per worsening: the module, the measure, the old and new value, and the functions behind it."""
    lines = []
    for mod, name, old, new in worsenings(base, head, moved):
        line = f"module {mod}: {name} rose from {old} to {new}"
        verb, named = _named(base, head, mod, name, moved or {})
        lines.append(line + (f" ({verb}: {', '.join(named)})" if named else ""))
    return "\n".join(lines)


def _named(
    base: dict[str, Any], head: dict[str, Any], mod: str, name: str, moved: dict[str, str]
) -> tuple[str, list[str]]:
    """What a worsening asks: the new imports to fix (issues #2509, #3505), or the functions to split."""
    lists = _IMPORT_LISTS.get(name)
    if lists is None:
        return "split", causes(base, head, mod, name, moved)
    held = upward_import.listed(base, _sources(head, mod, moved), lists)
    return "fix", upward_import.new_imports(held, upward_import.listed(head, {mod}, lists))


def read_history(path: Path) -> list[dict[str, Any]]:
    """Every recorded measurement, oldest first; an absent file is an empty history."""
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def append_history(path: Path, record: dict[str, Any]) -> bool:
    """Append ``record`` unless its commit is already there; True when it was written."""
    commit = record.get("commit")
    if any(r.get("commit") == commit for r in read_history(path)):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")
    return True


#: How many whole documents the documents folder keeps; the oldest go first (issue #1736).
KEPT_DOCUMENTS = 50


def _kept(folder: Path) -> list[tuple[str, Path]]:
    """Every kept document as (measured_at, path), oldest first; unreadable files are skipped."""
    found = []
    for path in folder.glob("*.json") if folder.is_dir() else ():
        doc = _load(path)
        if doc is not None:
            found.append((str(doc.get("measured_at", "")), path))
    return sorted(found)


def _load(path: Path) -> dict[str, Any] | None:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return doc if isinstance(doc, dict) and doc.get("schema") == SCHEMA else None


def keep_document(folder: Path, doc: dict[str, Any], *, limit: int = KEPT_DOCUMENTS) -> bool:
    """Keep the whole document of ``doc['commit']`` once; True when it was written.

    After writing, the oldest kept documents beyond ``limit`` are removed.
    """
    path = folder / f"{doc['commit']}.json"
    if path.exists():
        return False
    folder.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".part")
    partial.write_text(json.dumps(doc, sort_keys=True), encoding="utf-8")
    partial.replace(path)
    kept = _kept(folder)
    for _, old in kept[: max(len(kept) - limit, 0)]:
        old.unlink(missing_ok=True)
    return True


def kept_document(folder: Path, commit: str | None = None) -> dict[str, Any] | None:
    """The kept document of ``commit``, or the newest kept one; None when there is none.

    It only reads what ``keep_document`` wrote and never measures or raises.
    """
    if commit:
        return _load(folder / f"{commit}.json")
    kept = _kept(folder)
    return _load(kept[-1][1]) if kept else None


#: The folder in the state folder that keeps one whole document per commit (issue #1791).
DOCUMENTS_DIR = "quality"


def documents_folder() -> Path:
    """Where the whole document of each measured commit is kept."""
    return forms.state_dir() / DOCUMENTS_DIR


#: The history file's name in the state folder: one JSON line per main commit.
HISTORY_FILE = "quality-history.jsonl"


def history_file() -> Path:
    """Where the quality history is kept, for the command that writes it and the view that reads it."""
    return forms.state_dir() / HISTORY_FILE


def head_commit(checkout: Path) -> str:
    """The commit ``checkout`` stands on; empty when Git cannot tell."""
    try:
        return runner_git(checkout, "rev-parse", "HEAD").strip()
    except OSError, subprocess.CalledProcessError:
        return ""


def latest(checkout: Path, folder: Path | None = None) -> dict[str, Any] | None:
    """The kept document of the checkout's commit, else the newest kept one, else None.

    A fallback document names its own commit in ``commit``, so a reader can
    tell it from the checkout's. It never measures (issue #1791).
    """
    folder = documents_folder() if folder is None else folder
    commit = head_commit(checkout)
    own = kept_document(folder, commit) if commit else None
    return own if own is not None else kept_document(folder)
