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
import statistics
import subprocess
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from dev_org.core.generation.build.runner import _git as runner_git
from dev_org.core.observe.quality.quality import functions as worst_functions
from dev_org.core.observe.quality.quality import paths as layer_paths
from dev_org.core.observe.quality.quality import propagation, shortcuts, stability, unreached
from dev_org.core.observe.quality.quality import upward as upward_import
from dev_org.core.observe.quality.quality.profile import CLEAN, Profile
from dev_org.foundation.state import forms
from dev_org.foundation.support.graph import Digraph

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from pathlib import Path

    from dev_org.model.contracts.adapter_contracts.language import FileFacts, LanguageAdapter

SCHEMA = "dev-org.quality.v1"


def module_of(rel: Path, profile: Profile = CLEAN) -> str:
    """The module a file belongs to: a top-level package or file, looking through the folders that only group.

    Inside a split or grouping folder each file or folder it groups is its
    own module (ADR-DEV-047, rule 6), so a module moved into one keeps its
    identity.
    """
    parts = rel.with_suffix("").parts
    end = 1
    while end < len(parts) and profile.groups_entry(
        ".".join(parts[:end]), parts[end], is_folder=end + 1 < len(parts)
    ):
        end += 1
    return ".".join(parts[:end])


def only_marks_a_package(rel: Path, facts: FileFacts, profile: Profile = CLEAN) -> bool:
    """True for an ``__init__.py`` that only makes a grouping folder a package: no function, class or import.

    Such a file is no module of its own (ADR-DEV-047, rule 6). The move adds
    one to every new layer, area and domain folder so that Python and the
    linters see a package; counted, each would be a new module with nothing
    in it, and the module count would no longer match the one before. A split
    folder's own init is measured as before, empty or not.
    """
    if rel.name != "__init__.py" or not rel.parent.parts:
        return False
    folder = ".".join(rel.parts[:-1])
    if folder in profile.split or not profile.is_group(folder):
        return False
    return not (
        facts.functions or facts.classes or facts.imports or facts.type_imports or facts.dynamic_imports
    )


def grade(value: float, cuts: tuple[float, ...], *, higher_better: bool = False) -> str:
    """The letter A to E: A when ``value`` passes the first cut, E when it passes none."""
    for letter, cut in zip("ABCD", cuts, strict=True):
        if (value >= cut) if higher_better else (value <= cut):
            return letter
    return "E"


def target_module(name: str, known: set[str], profile: Profile = CLEAN) -> str | None:
    """The measured module a dotted import name (root package left off) lands in, or None outside."""
    return next((c for c in reversed(_candidates(name.split("."), profile)) if c in known), None)


def _candidates(parts: list[str], profile: Profile) -> list[str]:
    """The modules a dotted name may land in, outermost first: each prefix, and a grouping folder's init.

    An import name does not tell a file from a folder, so every named entry
    is followed; the caller keeps the deepest candidate that was measured.
    """
    found: list[str] = []
    end = 1
    while True:
        prefix = ".".join(parts[:end])
        found.append(prefix)
        if not profile.is_group(prefix):
            return found
        found.append(f"{prefix}.__init__")
        if end == len(parts) or not profile.groups_entry(prefix, parts[end], is_folder=True):
            return found
        end += 1


def cycles(graph: dict[str, set[str]]) -> list[list[str]]:
    """The groups of two or more modules that import each other round, each and all sorted."""
    rings = Digraph.of({m: sorted(graph[m]) for m in sorted(graph)}).cycles()
    return sorted(sorted(ring) for ring in rings if len(ring) > 1)


def derived_levels(modules: set[str], graph: dict[str, set[str]]) -> dict[str, int]:
    """Each module's level worked out from the imports: what imports nothing is 0, others one above.

    Modules in one cycle share a level, so the levels always form an order.
    """
    levels = Digraph.of({m: sorted(graph.get(m, ())) for m in sorted(modules)}).levels()
    return {m: levels[m] for m in modules}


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
    """Measure the tree at ``root``; ``coverage`` is coverage.py's map, ``changes`` commits per module."""
    tallies: dict[str, _Tally] = {}
    read: dict[str, list[FileFacts]] = defaultdict(list)
    for path in adapter.files(root):
        facts = adapter.read(root, path)
        if only_marks_a_package(path.relative_to(root), facts, profile):
            continue
        mod = module_of(path.relative_to(root), profile)
        tally = tallies.setdefault(mod, _Tally(profile.limits))
        tally.read(facts)
        _read_coverage(path, tally, coverage)
        read[mod].append(facts)
    graph = _Graph(import_edges(read, profile))
    known = set(tallies)
    # stability, abstractness and SDP breaks (issue #2085); painful by changes (issue #3652)
    held = stability.measure(dict(read), graph.adjacency(), graph.edges, _blind(tallies), changes)
    doc = _document(tallies, graph, _place(known, graph.adjacency(), profile), profile, _Read(read, held))
    doc[unreached.FIELD] = unreached.unreached((f for items in read.values() for f in items), profile.entries)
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
    place: _Placement,
    profile: Profile,
    facts: _Read,
) -> dict[str, Any]:
    read, held = facts.files, facts.held
    adjacency = graph.adjacency()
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
    seen = set(tallies) - _blind(tallies)
    system[shortcuts.FAN_OUT] = shortcuts.command_fan_out(adjacency, profile.watched_commands, seen)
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


def _layer_imports(graph: _Graph, place: _Placement) -> dict[str, list[Any]]:
    """Imports between layers, the module pairs importing up the layers (issue #1700), and all module pairs.

    ``module_edges`` lets the ratchet tell an import main already had from a new one (issue #5486).
    """
    by_layer: dict[tuple[str, str], int] = defaultdict(int)
    upward = []
    rank = place.rank()
    for (a, b), n in sorted(graph.edges.items()):
        if place.layer[a] != place.layer[b]:
            by_layer[(place.layer[a], place.layer[b])] += n
        if rank[b] > rank[a]:
            upward.append({"from": a, "to": b, "imports": n})
    edges = [{"from": a, "to": b, "imports": n} for (a, b), n in sorted(by_layer.items())]
    pairs = [[a, b] for a, b in sorted(graph.edges)]
    return {"layer_edges": edges, "upward": upward, "module_edges": pairs}


@dataclass
class _Read:
    """Each module's file facts, and its stability with the painful ones marked by their changes."""

    files: dict[str, list[FileFacts]]
    held: dict[str, stability.Stability]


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
    sdp = sum(links.held[n].sdp_clear for n in names)
    deps = sum(links.held[n].dependencies for n in names)
    return {
        "upward_imports": ups,
        "modules_in_cycles": cyc,
        "in_pain": pain,
        "sdp_clear": sdp,
        "noqa": _total(links.held[n].noqa for n in names),
        "_coupling": ups + cyc + _counted_pain(links.held, names) + stability.sdp_points(sdp, deps),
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
    extra["coupling_points"] = ups + cyc + _counted_pain(held, held) + stability.sdp_points(sdp, deps)
    extra[propagation.COST] = propagation.cost(links.reach.values(), len(tallies))
    if "imports" in tally.unmeasured:
        extra |= {"coupling_points": None, propagation.COST: None}
    coupling = _propagation_grade(extra[propagation.COST], ups + cyc, profile)
    return _record(tally, coupling, {**extra, "module_cycles": module_cycles}, profile)


def _counted_pain(held: dict[str, stability.Stability], names: Iterable[str]) -> int:
    """The modules of ``names`` whose zone of pain counts in the coupling sum (issue #3652)."""
    return sum(held[n].counted_pain() for n in names)


def _propagation_grade(cost: float | None, breaks: int, profile: Profile) -> str | None:
    """The system's coupling letter from its propagation cost, capped at D by ``breaks`` (issue #4150)."""
    if cost is None:
        return None
    return propagation.capped(grade(cost, profile.cuts["propagation"]), breaks)


def _total(counts: Iterable[int | None]) -> int | None:
    """The sum of counts, or None when any of them was not counted."""
    items = list(counts)
    return None if any(n is None for n in items) else sum(n or 0 for n in items)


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
