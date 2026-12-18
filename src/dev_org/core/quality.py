"""Code quality of a source tree, per module, per layer and for the system (issue #1609).

The method follows the Quality tab demo the owner approved (epic #1608):
cyclomatic complexity per function counted the way radon counts it, file and
function size, the import graph between modules, each module's layer and rank,
cycles between modules, and line and branch coverage when a coverage.py JSON
report exists. Every record carries its measures and a letter grade A to E.

The history is a JSON-lines file with one record per main commit: appending
the same commit twice keeps the first.
"""

from __future__ import annotations

import ast
import json
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

SCHEMA = "dev-org.quality.v1"
BIG_FILE = 800
LONG_FUNC = 80
#: A function above this complexity counts as complex; above twice it, very complex.
COMPLEX = 10
PACKAGE = "dev_org"

#: Layer of each top-level package or file of ``src/dev_org``; others are support.
LAYER_OF_TOP = {
    "state": "state",
    "policy": "policy",
    "agents": "agents",
    "gateway": "gateway",
    "providers": "machines",
    "runtime": "machines",
    "core": "core",
    "service": "service",
    "settings": "service",
    "follow": "service",
    "loop_control": "service",
    "reconcilers": "service",
    "commands": "commands",
    "cli": "commands",
    "cli_shell": "commands",
    "cli_view": "commands",
    "completion": "commands",
    "tui": "tui",
    "voice": "voice",
    "rest": "api",
    "mcp": "api",
}
#: The shared core files the module map calls core-common.
CORE_COMMON = frozenset(
    {
        "core.labels",
        "core.branches",
        "core.board",
        "core.board_states",
        "core.lifecycle",
        "core.slice_parser",
        "core.verdicts",
        "core.record",
    }
)
#: An import may point to the same or a lower rank; a higher one is upward.
RANK = {
    "state": 0,
    "support": 0,
    "policy": 1,
    "core-common": 1,
    "agents": 2,
    "gateway": 2,
    "machines": 2,
    "core": 3,
    "service": 4,
    "commands": 5,
    "tui": 5,
    "voice": 5,
    "api": 5,
}
#: Packages whose files or sub-folders each count as their own module.
SPLIT = ("core", "commands")
_BRANCHES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp, ast.Assert, ast.ExceptHandler)
_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)


def module_of(rel: Path) -> str:
    """The module a file belongs to: a top-level package or file; in core and commands, its file or folder."""
    parts = rel.with_suffix("").parts
    if parts[0] in SPLIT and len(parts) > 1:
        return f"{parts[0]}.{parts[1]}"
    return parts[0]


def layer_of(module: str) -> str:
    """The layer a module sits in."""
    if module in CORE_COMMON:
        return "core-common"
    return LAYER_OF_TOP.get(module.split(".", maxsplit=1)[0], "support")


def grade(value: float, cuts: tuple[float, float, float, float], *, higher_better: bool = False) -> str:
    """The letter A to E: A when ``value`` passes the first cut, E when it passes none."""
    for letter, cut in zip("ABCD", cuts, strict=True):
        if (value >= cut) if higher_better else (value <= cut):
            return letter
    return "E"


def _node_complexity(node: ast.AST) -> int:
    if isinstance(node, _BRANCHES):
        extra = 1 if isinstance(node, (ast.For, ast.AsyncFor, ast.While)) and node.orelse else 0
        return 1 + extra
    if isinstance(node, ast.Try):
        return 1 if node.orelse else 0
    if isinstance(node, ast.BoolOp):
        return len(node.values) - 1
    if isinstance(node, ast.comprehension):
        return 1 + len(node.ifs)
    if isinstance(node, ast.match_case):
        return 1
    return 0


def complexity(func: ast.AST) -> int:
    """Cyclomatic complexity of one function, nested functions and classes left out, as radon counts it."""
    total = 1
    stack = list(ast.iter_child_nodes(func))
    while stack:
        node = stack.pop()
        if isinstance(node, (*_FUNCS, ast.ClassDef)):
            continue
        total += _node_complexity(node)
        stack.extend(ast.iter_child_nodes(node))
    return total


def functions(tree: ast.AST) -> Iterator[tuple[int, int]]:
    """(complexity, length in lines) for each function, method and closure."""
    for node in ast.walk(tree):
        if isinstance(node, _FUNCS):
            yield complexity(node), (node.end_lineno or node.lineno) - node.lineno + 1


def _type_checking(node: ast.If) -> bool:
    test = node.test
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _from_target(node: ast.ImportFrom, pkg: list[str]) -> str:
    if not node.level:
        return node.module or ""
    base = pkg[: len(pkg) - (node.level - 1)]
    return ".".join(base + ([node.module] if node.module else []))


def imports(tree: ast.AST, rel: Path) -> list[str]:
    """Each dotted ``dev_org`` name the file imports, type-only imports left out."""
    pkg = [PACKAGE, *rel.with_suffix("").parts][:-1]
    found: list[str] = []
    stack = [tree]
    while stack:
        node = stack.pop()
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.If) and _type_checking(child):
                continue
            if isinstance(child, ast.Import):
                found += [a.name for a in child.names if a.name.startswith(PACKAGE + ".")]
            elif isinstance(child, ast.ImportFrom):
                mod = _from_target(child, pkg)
                if mod == PACKAGE or mod.startswith(PACKAGE + "."):
                    found += [f"{mod}.{a.name}" for a in child.names]
            stack.append(child)
    return found


def target_module(name: str, known: set[str]) -> str | None:
    """The measured module a dotted import name lands in, or None outside the tree."""
    parts = name.removeprefix(PACKAGE + ".").split(".")
    if parts[0] in SPLIT:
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


@dataclass
class _Tally:
    """What one module or layer adds up to while files are read."""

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

    def add(self, other: _Tally) -> None:
        for name in ("files", "lines", "big_files", "big_lines", "long", "stmts", "covered", "branches"):
            setattr(self, name, getattr(self, name) + getattr(other, name))
        self.branches_cov += other.branches_cov
        self.cov_files += other.cov_files
        self.cc += other.cc

    def coverage(self) -> float | None:
        total = self.stmts + self.branches
        if not total or not self.cov_files:
            return None
        return round(100 * (self.covered + self.branches_cov) / total, 1)


def source_files(root: Path) -> list[Path]:
    """Every Python file under ``root``, test folders and caches left out."""
    return sorted(
        p
        for p in root.rglob("*.py")
        if "tests" not in p.relative_to(root).parts and "__pycache__" not in p.parts
    )


def _coverage_of(path: Path, cov: dict[str, Any] | None) -> dict[str, Any] | None:
    if cov is None:
        return None
    for key in (str(path), str(path.resolve())):
        if key in cov:
            return dict(cov[key]["summary"])
    return next((dict(v["summary"]) for k, v in cov.items() if str(path).endswith(k)), None)


def _read_file(path: Path, tally: _Tally, cov: dict[str, Any] | None) -> ast.AST:
    text = path.read_text(encoding="utf-8")
    lines = text.count("\n")
    tree = ast.parse(text)
    tally.files += 1
    tally.lines += lines
    if lines > BIG_FILE:
        tally.big_files += 1
        tally.big_lines += lines
    for cc, length in functions(tree):
        tally.cc.append(cc)
        tally.long += length > LONG_FUNC
    summary = _coverage_of(path, cov)
    if summary:
        tally.stmts += summary.get("num_statements", 0)
        tally.covered += summary.get("covered_lines", 0)
        tally.branches += summary.get("num_branches", 0)
        tally.branches_cov += summary.get("covered_branches", 0)
        tally.cov_files += 1
    return tree


def _cc_measures(cc: list[int]) -> dict[str, Any]:
    return {
        "functions": len(cc),
        "cc_mean": round(statistics.mean(cc), 2) if cc else 0,
        "cc_max": max(cc, default=0),
        "over_10": sum(c > COMPLEX for c in cc),
        "over_20": sum(c > 2 * COMPLEX for c in cc),
    }


def _grades(tally: _Tally, coupling: int) -> tuple[dict[str, str | None], str]:
    share10 = 100 * sum(c > COMPLEX for c in tally.cc) / max(len(tally.cc), 1)
    cov = tally.coverage()
    grades: dict[str, str | None] = {
        "complexity": grade(share10, (2, 4, 7, 12)),
        "coupling": grade(coupling, (0, 2, 5, 10)),
        "coverage": grade(cov, (90, 80, 70, 60), higher_better=True) if cov is not None else None,
        "size": grade(100 * tally.big_lines / max(tally.lines, 1), (0, 10, 25, 50)),
    }
    letters = ["ABCDE".index(v) for v in grades.values() if v]
    overall = "ABCDE"[min(4, int(statistics.mean(letters) + 0.5))]
    return grades, overall


def _record(tally: _Tally, coupling: int, extra: dict[str, Any]) -> dict[str, Any]:
    grades, overall = _grades(tally, coupling)
    return {
        **extra,
        "files": tally.files,
        "lines": tally.lines,
        **_cc_measures(tally.cc),
        "functions_over_80": tally.long,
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

    def upward(self) -> dict[str, int]:
        """Imports per module that point to a higher-ranked layer."""
        out: dict[str, int] = defaultdict(int)
        for (a, b), n in self.edges.items():
            if RANK[layer_of(b)] > RANK[layer_of(a)]:
                out[a] += n
        return out


def measure(root: Path, coverage: dict[str, Any] | None = None) -> dict[str, Any]:
    """Measure the package at ``root`` (``src/dev_org``); ``coverage`` is coverage.py's ``files`` map."""
    tallies: dict[str, _Tally] = defaultdict(_Tally)
    trees: dict[str, list[tuple[ast.AST, Path]]] = defaultdict(list)
    for path in source_files(root):
        rel = path.relative_to(root)
        mod = module_of(rel)
        trees[mod].append((_read_file(path, tallies[mod], coverage), rel))
    known = set(tallies)
    graph = _Graph()
    for mod, items in trees.items():
        for tree, rel in items:
            for name in imports(tree, rel):
                target = target_module(name, known)
                if target and target != mod:
                    graph.edges[(mod, target)] += 1
    return _document(tallies, graph)


def _document(tallies: dict[str, _Tally], graph: _Graph) -> dict[str, Any]:
    adjacency = graph.adjacency()
    module_cycles = cycles(adjacency)
    in_cycle = {m for c in module_cycles for m in c}
    upward = graph.upward()
    fan_in: dict[str, int] = defaultdict(int)
    for targets in adjacency.values():
        for t in targets:
            fan_in[t] += 1
    modules = [
        _record(
            tally,
            upward[name] + (name in in_cycle),
            {
                "module": name,
                "layer": layer_of(name),
                "fan_in": fan_in[name],
                "fan_out": len(adjacency.get(name, ())),
                "upward_imports": upward[name],
                "in_cycle": name in in_cycle,
            },
        )
        for name, tally in sorted(tallies.items())
    ]
    return {
        "schema": SCHEMA,
        "modules": modules,
        "layers": _layers(tallies, upward, in_cycle),
        "system": _system(tallies, upward, in_cycle, module_cycles),
    }


def _layers(tallies: dict[str, _Tally], upward: dict[str, int], in_cycle: set[str]) -> list[dict[str, Any]]:
    out = []
    for layer in sorted(RANK, key=lambda x: (RANK[x], x)):
        names = [n for n in sorted(tallies) if layer_of(n) == layer]
        if not names:
            continue
        tally = _Tally()
        for name in names:
            tally.add(tallies[name])
        ups = sum(upward[n] for n in names)
        cyc = sum(n in in_cycle for n in names)
        extra = {"layer": layer, "rank": RANK[layer], "modules": len(names)}
        extra |= {"upward_imports": ups, "modules_in_cycles": cyc}
        out.append(_record(tally, ups + cyc, extra))
    return out


def _system(
    tallies: dict[str, _Tally], upward: dict[str, int], in_cycle: set[str], module_cycles: list[list[str]]
) -> dict[str, Any]:
    tally = _Tally()
    for item in tallies.values():
        tally.add(item)
    ups = sum(upward.values())
    extra = {"modules": len(tallies), "upward_imports": ups, "modules_in_cycles": len(in_cycle)}
    return _record(tally, ups + len(in_cycle), {**extra, "module_cycles": module_cycles})


#: The module measures that may fall but never rise (issue #1651, acceptance A87).
RATCHET_MEASURES = ("over_10", "over_20", "files_over_800", "upward_imports", "in_cycle")


def worsenings(base: dict[str, Any], head: dict[str, Any]) -> list[tuple[str, str, int, int]]:
    """(module, measure, old, new) for each ratchet measure that rose from ``base`` to ``head``.

    Both are :func:`measure` documents. A module absent from ``base`` is new
    and sets its own bar, so it never counts as worse.
    """
    before = {m["module"]: m for m in base["modules"]}
    found = []
    for mod in head["modules"]:
        old = before.get(mod["module"])
        if old is None:
            continue
        for name in RATCHET_MEASURES:
            was, now = int(old[name]), int(mod[name])
            if now > was:
                found.append((mod["module"], name, was, now))
    return found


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
