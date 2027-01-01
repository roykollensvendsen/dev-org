#!/usr/bin/env python3
"""Move every module of dev-org into the layer and domain folders of ADR-DEV-047, in one scripted run.

Before the move, ``src/dev_org`` holds 74 entries with no visible layer and
``core/`` holds more than 200 flat files. ADR-DEV-047 puts each module in a
layer folder (foundation, model, adapters, core, service, entries) and a
domain folder inside it, so the path shows what a module may import. Where
each module goes is written once, in the rename table
``src/dev_org/core/quality/renames.toml``; this script reads that table when
it runs and does the rest:

1. refuses a dirty tree, a table row with a Python keyword in its path, and a
   Python module under ``src/dev_org`` the table does not place;
2. moves every module with ``git mv`` (a package moves whole, its own
   ``tests/``, ``module.toml`` and ``AGENTS.md`` with it) and commits the moves
   of each layer folder on their own, so ``git log --follow`` keeps history;
3. adds the ``__init__.py`` of each new folder and a ``module.toml`` per new
   domain folder, with its purpose and the sibling domains it may use;
4. rewrites every reference to a moved module: import statements (through
   the syntax tree), dotted names in code and in strings such as mock
   targets, module names in TOML and JSON, and ``src/dev_org/...`` paths in
   the tests, docs, skills, guides, workflows and ``pyproject.toml``;
5. sorts and formats the Python files it changed with ruff, and prints a
   summary with everything it could not resolve.

A tree that is already moved is left as it is. Run it from the repository's
root: ``python3 scripts/folder_move.py [--commit] [--trailer TEXT]``.
"""

from __future__ import annotations

import argparse
import ast
import io
import keyword
import re
import shutil
import subprocess
import sys
import tokenize
import tomllib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

PACKAGE = "dev_org"
SRC = Path("src") / PACKAGE
TABLE_OLD = SRC / "core" / "quality" / "renames.toml"
ME = Path("scripts") / "folder_move.py"

#: The layer folders, bottom first, and each one's purpose (ADR-DEV-047, rule 1).
LAYERS = {
    "foundation": "What everything stands on: the store of records, small helpers and the mandates.",
    "model": "The shared rules: what an issue, a board, a slice or a CI run is.",
    "adapters": "The outside world: the engines, GitHub and the machines work runs on.",
    "core": "What dev-org does: plan, pick, deliver, merge and watch.",
    "service": "The composition root, which puts the core and the adapters together.",
    "entries": "What a person or another program starts: the command line, terminal view, voice and API.",
}

#: Inside each layer its domain folders, bottom first: a sideways import points down this order
#: (ADR-DEV-047, rule 3), with the one-line purpose of each.
DOMAINS: dict[str, dict[str, str]] = {
    "foundation": {
        "state": "The store of records and the reader of the loop's trace file.",
        "archive": "dev-org's own backup of old issues and pull requests.",
        "support": "Small helpers that import at most the store: git, tokens, text fitting and the graph.",
        "policy": "Who may do what: the mandates.",
    },
    "model": {
        "contracts": "The contracts the core defines and the adapters fulfil.",
        "machines": "Places, limits and the machines door as plain values.",
        "names": "The labels and branch names that steer the loop.",
        "slices": "The slice grammar and the checks on an issue body.",
        "results": "What a check, a CI run, a verdict or a cost looks like.",
        "board": "The board model: states, holds, files, lifecycle and blockers.",
        "backlog": "The refill and groom rules the adapters may follow.",
    },
    "adapters": {
        "machines": "Rented and remote machines: the providers and the runtime.",
        "gateway": "GitHub and the other outside systems.",
        "agents": "The engines: Claude Code, Codex, OpenCode and the scripted one.",
    },
    "core": {
        "generation": "dev-org building and judging its own next version.",
        "merge": "Getting a pull request onto main and keeping main green.",
        "observe": "What happened and how well: log, report, views, flow, quality and watch.",
        "plan": "What to work on next: groom, spec, slices, module owners and new repositories.",
        "board": "The issues on the board and the loop that picks them.",
        "delivery": "One issue's attempt, from its start to its pull request.",
        "run": "Where work runs and how sessions talk.",
    },
    "service": {
        "settings": "The operator's settings.",
        "hosts": "Which machine, hub and GitHub identity a run uses.",
        "journal": "Events into records, the follow view and the quality history.",
        "loop": "The loop's composition: the service, the entry service, loop control and wiring.",
        "delivery": "A delivery's composition: attempts, engine choice and spend, and steering.",
        "board": "The board and pull request adapters the reading commands use.",
    },
    "entries": {
        "api": "The REST and MCP interfaces.",
        "cli": "The command line's shell and the parts several verbs share.",
        "commands": "One file or folder per command-line verb.",
        "tui": "The terminal view, dev-org top.",
        "voice": "The voice plug-in.",
    },
}

#: Folders that hold no Python module and so have no row in the table, with their new place.
DATA_FOLDERS = {"core/repository_templates": "core/plan/repository/repository_templates"}
#: Entries of ``src/dev_org`` that stay where they are without a row.
STAYS = {"py.typed", "schemas", "core/tests", "_version.py"}

#: Tracked files the rewrite leaves alone: dated records, the history, the table itself, this script.
SKIP_PREFIXES = ("decisions/", "CHANGELOG.md", "docs/changelog/")
TEXT_SUFFIXES = {
    ".py",
    ".md",
    ".toml",
    ".json",
    ".yml",
    ".yaml",
    ".txt",
    ".sh",
    ".cfg",
    ".ini",
    ".rst",
    ".html",
}

DOTTED = re.compile(r"(?<![\w.])dev_org(?:\.[A-Za-z_]\w*)+")
LINE_LIMIT = 110
PATH = re.compile(r"(?<![\w/.])(?:src/dev_org(?:/[\w.\-]+)*|dev_org(?:/[\w.\-]+)+)/?")
#: A string that is one path below the package, as ``"commands/audit.py"`` or ``"providers/"``.
INNER_IN_TEXT = re.compile(r"(?<![\w/.\-])[a-z_]+(?:/[\w\-]+)*/[\w\-]+(?:\.py|/)(?![\w/])")
INNER = re.compile(r"[a-z_]+(?:/[\w.\-]+)*(?:\.py|/)")


@dataclass
class Summary:
    """What the run did, counted by kind, and what it could not resolve."""

    moved_files: int = 0
    moved_entries: int = 0
    counts: Counter[str] = field(default_factory=Counter)
    files_changed: set[str] = field(default_factory=set)
    unresolved: Counter[str] = field(default_factory=Counter)
    notes: list[str] = field(default_factory=list)


def git(*args: str, capture: bool = True) -> str:
    """Run one git command in the current folder and return its output."""
    done = subprocess.run(["git", *args], capture_output=capture, text=True, check=True)
    return done.stdout if capture else ""


# --------------------------------------------------------------------------- the plan


@dataclass
class Plan:
    """The rename table, read into the moves and the maps the rewrite needs."""

    table: dict[str, str]
    #: Each move, as a path relative to src/dev_org, from its old place to its new one.
    moves: list[tuple[str, str]]
    #: Old dotted name (without the package) to new, longest first when matched by prefix.
    names: dict[str, str]
    #: Every tracked file under src/dev_org, relative to it, and where it goes.
    files: dict[str, str]
    #: Old folders that move whole, relative to src/dev_org, to their new place.
    folders: dict[str, str]
    #: Every old dotted module or package name under the package (without the package).
    old_modules: set[str]
    #: Each file's new path under src/dev_org back to its old one.
    reverse: dict[str, str] = field(default_factory=dict)


def read_table(path: Path) -> dict[str, str]:
    """The rename table: old measured module name to its new dotted path under the package."""
    return dict(tomllib.loads(path.read_text())["renames"])


def problems_of(table: dict[str, str], tracked: list[str]) -> list[str]:
    """Why the table cannot be applied: keyword paths, shared targets, unplaced modules."""
    found = [
        f"{old} -> {new}: '{part}' is a Python keyword, so no import statement can name it"
        for old, new in table.items()
        for part in new.split(".")
        if keyword.iskeyword(part)
    ]
    targets = Counter(table.values())
    found += [f"{new} is the target of {count} rows" for new, count in targets.items() if count > 1]
    found += [
        f"{old} -> {new}: the last part changes, which this script does not rewrite"
        for old, new in table.items()
        if old.split(".")[-1] != new.split(".")[-1]
    ]
    for rel in tracked:
        stays = any(rel == s or rel.startswith(s + "/") for s in STAYS)
        data = any(rel.startswith(d + "/") for d in DATA_FOLDERS)
        if owner_of(rel, table) is None and not stays and not data:
            found.append(f"src/dev_org/{rel} has no row in the rename table")
    return found


def owner_of(rel: str, table: dict[str, str]) -> str | None:
    """The table row a file under src/dev_org belongs to: its module or the package around it."""
    parts = Path(rel).with_suffix("").parts
    for end in range(len(parts), 0, -1):
        key = ".".join(parts[:end])
        if key in table:
            return key
    return None


def build_plan(table: dict[str, str], tracked: list[str]) -> Plan:
    """The moves and maps for ``table`` over the tracked files under src/dev_org."""
    src = SRC
    new_names = set(table.values())
    prefixes = {".".join(n.split(".")[:i]) for n in new_names for i in range(1, len(n.split(".")))}
    moves: list[tuple[str, str]] = []
    folders: dict[str, str] = dict(DATA_FOLDERS)
    names: dict[str, str] = {}
    for old, new in sorted(table.items()):
        if old.endswith("__init__"):
            if old != "__init__":
                names[old.removesuffix(".__init__")] = new.removesuffix(".__init__")
            if old != new:
                moves.append((old.replace(".", "/") + ".py", new.replace(".", "/") + ".py"))
            continue
        names[old] = new
        if old == new:
            continue
        old_rel = old.replace(".", "/")
        new_rel = new.replace(".", "/")
        if (src / old_rel).is_dir():
            moves.append((old_rel, new_rel))
            folders[old_rel] = new_rel
        elif new in prefixes:
            # The module is also the folder its parts move into: its code becomes that package's init.
            moves.append((old_rel + ".py", new_rel + "/__init__.py"))
        else:
            moves.append((old_rel + ".py", new_rel + ".py"))
    moves += list(DATA_FOLDERS.items())
    files: dict[str, str] = {}
    by_source = dict(moves)
    for rel in tracked:
        files[rel] = rel
        for old, new in by_source.items():
            if rel == old:
                files[rel] = new
            elif rel.startswith(old + "/"):
                files[rel] = new + rel[len(old) :]
    old_modules: set[str] = set()
    for rel in tracked:
        if rel.endswith(".py"):
            parts = Path(rel).with_suffix("").parts
            if parts[-1] == "__init__":
                parts = parts[:-1]
            for end in range(1, len(parts) + 1):
                old_modules.add(".".join(parts[:end]))
    return Plan(table, moves, names, files, folders, old_modules, {new: old for old, new in files.items()})


# --------------------------------------------------------------------------- name and path maps


def map_dotted(name: str, plan: Plan, summary: Summary | None = None) -> str:
    """The new dotted name for an old ``dev_org.x.y`` name, matched by its longest moved prefix."""
    parts = name.split(".")
    if parts[0] != PACKAGE or len(parts) == 1:
        return name
    rest = parts[1:]
    for end in range(len(rest), 0, -1):
        key = ".".join(rest[:end])
        if key in plan.names:
            return ".".join([PACKAGE, plan.names[key], *rest[end:]])
    if summary is not None and rest[0] in {m.split(".")[0] for m in plan.old_modules}:
        summary.unresolved[f"dotted name {name}"] += 1
    return name


def map_path(text: str, plan: Plan, summary: Summary) -> str:
    """The new ``src/dev_org/...`` path for an old one: a file, a module without suffix, or a folder."""
    trail = ""
    core = text
    while core.endswith(".") and not core.endswith(".."):
        trail = "." + trail
        core = core[:-1]
    slash = core.endswith("/")
    head = str(SRC) if core.startswith(str(SRC)) else PACKAGE
    rel = core.removeprefix(head).strip("/")
    if not rel:
        return text
    new = _mapped_rel(rel, plan)
    if new is None:
        new = _scattered(rel, plan)
        if new != rel:
            summary.unresolved[f"path {core} (its files scatter; written as {head}/{new})"] += 1
    return f"{head}/{new}" + ("/" if slash else "") + trail


def _mapped_rel(rel: str, plan: Plan) -> str | None:
    """The new place of one path relative to src/dev_org, or None when its contents scatter."""
    if rel in plan.files:
        return plan.files[rel]
    if rel + ".py" in plan.files:
        moved = plan.files[rel + ".py"]
        return moved.removesuffix("/__init__.py").removesuffix(".py")
    best = max(
        (old for old in plan.folders if rel == old or rel.startswith(old + "/")), key=len, default=None
    )
    if best is not None:
        return plan.folders[best] + rel[len(best) :]
    inside = [old for old in plan.files if old.startswith(rel + "/")]
    if all(plan.files[old] == old for old in inside):
        return rel  # not a moved path: a glob, a new file, or a folder that stays
    places = set()
    for old in inside:
        rest, new = old[len(rel) + 1 :], plan.files[old]
        places.add(new[: -len(rest) - 1] if new.endswith("/" + rest) else None)
    if len(places) == 1 and None not in places:
        return places.pop()
    return None


def _scattered(rel: str, plan: Plan) -> str:
    """Where most files of a folder whose files scatter go: the folder itself if it stays."""
    kept = [old for old in plan.files if old.startswith(rel + "/") and plan.files[old].startswith(rel + "/")]
    if kept:
        return rel
    places = Counter(
        plan.files[old][: -len(old) + len(rel)] if plan.files[old].endswith(old[len(rel) :]) else ""
        for old in plan.files
        if old.startswith(rel + "/")
    )
    return places.most_common(1)[0][0] or rel


def rewrite_text(text: str, plan: Plan, summary: Summary, *, kind: str) -> str:
    """Dotted names and src/dev_org paths in plain text, counted under ``kind``."""

    def dotted(match: re.Match[str]) -> str:
        new = map_dotted(match.group(0), plan, summary)
        if new != match.group(0):
            summary.counts[f"{kind} names"] += 1
        return new

    def path(match: re.Match[str]) -> str:
        new = map_path(match.group(0), plan, summary)
        if new != match.group(0):
            summary.counts["paths"] += 1
        return new

    def inner(match: re.Match[str]) -> str:
        rel = match.group(0).rstrip("/")
        new = plan.files.get(rel) or plan.folders.get(rel)
        if new is None or new == rel:
            return match.group(0)
        summary.counts["package paths"] += 1
        return new + ("/" if match.group(0).endswith("/") else "")

    text = PATH.sub(path, DOTTED.sub(dotted, text))
    return text if kind == "string" else INNER_IN_TEXT.sub(inner, text)


# --------------------------------------------------------------------------- Python files


def _offsets(text: str) -> list[int]:
    starts = [0]
    for line in text.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    return starts


def _is_module(full: str, plan: Plan) -> bool:
    rest = full.removeprefix(PACKAGE + ".")
    return rest in plan.old_modules or rest in plan.names


def _import_from_edit(
    node: ast.ImportFrom, text: str, starts: list[int], plan: Plan, summary: Summary
) -> tuple[int, int, str] | None:
    """The edit that points one ``from dev_org... import`` statement at the new names, if any."""
    module = node.module or ""
    groups: dict[str, list[tuple[str, str | None]]] = {}
    for alias in node.names:
        full = f"{module}.{alias.name}"
        if alias.name != "*" and _is_module(full, plan):
            parent, _, last = map_dotted(full, plan, summary).rpartition(".")
            groups.setdefault(parent, []).append((last, alias.asname))
        else:
            groups.setdefault(map_dotted(module, plan, summary), []).append((alias.name, alias.asname))
    start = starts[node.lineno - 1] + node.col_offset
    end = starts[node.end_lineno - 1] + node.end_col_offset  # type: ignore[operator]
    old = text[start:end]
    if len(groups) == 1:
        (parent,) = groups
        if parent == module:
            return None
        head = re.match(r"from\s+([\w.\s\\]+?)\s+import\b", old)
        if head is None:
            summary.unresolved[f"import statement {old[:60]!r}"] += 1
            return None
        summary.counts["import statements"] += 1
        return start + head.start(1), start + head.end(1), parent
    if "#" in old:
        summary.notes.append(f"a comment inside a split import was dropped: {old[:80]!r}")
    indent = " " * node.col_offset
    lines = [
        f"from {parent} import " + ", ".join(n if a is None else f"{n} as {a}" for n, a in names)
        for parent, names in groups.items()
    ]
    summary.counts["import statements"] += 1
    summary.counts["import statements split"] += 1
    return start, end, ("\n" + indent).join(lines)


def rewrite_python(text: str, plan: Plan, summary: Summary, rel: str) -> str:
    """Imports, dotted names in code, and names and paths in strings of one Python file."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        summary.unresolved[f"{rel}: not Python 3 syntax, rewritten as text"] += 1
        return rewrite_text(text, plan, summary, kind="text")
    starts = _offsets(text)
    edits: list[tuple[int, int, str]] = []
    spans: list[tuple[int, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0:
            module = node.module or ""
            if module == PACKAGE or module.startswith(PACKAGE + "."):
                start = starts[node.lineno - 1] + node.col_offset
                end = starts[node.end_lineno - 1] + node.end_col_offset  # type: ignore[operator]
                spans.append((start, end))
                edit = _import_from_edit(node, text, starts, plan, summary)
                if edit is not None:
                    edits.append(edit)
    joined, joined_spans = path_joins(tree, text, starts, plan, summary)
    edits += joined
    spans += joined_spans
    edits += file_parents(tree, starts, plan, summary, rel)
    tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        start = starts[tok.start[0] - 1] + tok.start[1]
        if any(a <= start < b for a, b in spans):
            i += 1
            continue
        if tok.type == tokenize.NAME and tok.string == PACKAGE and not _after_dot(tokens, i):
            j = i
            while j + 2 < len(tokens) and tokens[j + 1].string == "." and tokens[j + 2].type == tokenize.NAME:
                j += 2
            name = "".join(t.string for t in tokens[i : j + 1])
            end = starts[tokens[j].end[0] - 1] + tokens[j].end[1]
            if text[start:end] == name:
                new = map_dotted(name, plan, summary)
                if new != name:
                    edits.append((start, end, new))
                    summary.counts["code names"] += 1
            i = j + 1
            continue
        if tok.type == tokenize.STRING or tok.type == getattr(tokenize, "FSTRING_MIDDLE", -1):
            end = starts[tok.end[0] - 1] + tok.end[1]
            new = _string(text[start:end], plan, summary, in_test="tests" in Path(rel).parts)
            if new != text[start:end]:
                edits.append((start, end, new))
        i += 1
    for start, end, new in sorted(edits, reverse=True):
        text = text[:start] + new + text[end:]
    return text


def _span(node: ast.AST, starts: list[int]) -> tuple[int, int]:
    start = starts[node.lineno - 1] + node.col_offset  # type: ignore[attr-defined]
    return start, starts[node.end_lineno - 1] + node.end_col_offset  # type: ignore[attr-defined]


def _chain(node: ast.expr) -> tuple[ast.expr, list[ast.expr]]:
    """The leftmost operand of an ``a / b / c`` path join and the operands after it."""
    rights: list[ast.expr] = []
    while isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        rights.append(node.right)
        node = node.left
    return node, rights[::-1]


def _strings(parts: list[ast.expr]) -> list[ast.Constant]:
    """The leading operands that are plain strings."""
    found = []
    for part in parts:
        if not (isinstance(part, ast.Constant) and isinstance(part.value, str)):
            break
        found.append(part)
    return found


def _joined(node: ast.expr, known: dict[str, str]) -> tuple[str, str, list[ast.Constant]] | None:
    """For a join under src/dev_org: its base folder, the path it spells, and the strings after the base.

    The base is either a name this file set to a folder under src/dev_org, or
    the strings "src" / "dev_org" inside the join itself.
    """
    base, rights = _chain(node)
    strings = _strings(rights)
    values = [str(c.value) for c in strings]
    if isinstance(base, ast.Name) and base.id in known:
        prefix, tail = known[base.id], strings
    elif _package_files(base) is not None:
        prefix, tail = str(_package_files(base)), strings
    elif "dev_org" in values and values.index("dev_org") > 0 and values[values.index("dev_org") - 1] == "src":
        cut = values.index("dev_org") + 1
        prefix, tail = "", strings[cut:]
    else:
        return None
    spelled = "/".join(p for p in [prefix, *(str(c.value) for c in tail)] if p)
    return prefix, spelled, tail


def _package_files(node: ast.expr) -> str | None:
    """The folder below src/dev_org of ``resources.files("dev_org.x")``, or None for any other expression."""
    if not (
        isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) == "files"
    ):
        return None
    arg = node.args[0] if len(node.args) == 1 else None
    if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.startswith(PACKAGE)):
        return None
    return "/".join(arg.value.split(".")[1:])


def path_joins(
    tree: ast.Module, source: str, starts: list[int], plan: Plan, summary: Summary
) -> tuple[list[tuple[int, int, str]], list[tuple[int, int]]]:
    """Edits for paths under src/dev_org joined part by part, as ``ROOT / "src" / "dev_org" / "x.py"``."""
    known: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            rights = _chain(node.value)[1]
            found = _joined(node.value, known) if rights and len(_strings(rights)) == len(rights) else None
            if found is not None:
                known[node.targets[0].id] = found[1]
    roots = [name for name, rel in known.items() if rel == ""]
    inner = {id(n.left) for n in ast.walk(tree) if isinstance(n, ast.BinOp)}
    edits: list[tuple[int, int, str]] = []
    spans: list[tuple[int, int]] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)) or id(node) in inner:
            continue
        found = _joined(node, known)
        if found is None or not found[2]:
            continue
        prefix, spelled, tail = found
        new = _mapped_rel(spelled, plan)
        if new is None:
            new = _scattered(spelled, plan)
            if new != spelled:
                summary.unresolved[
                    f"joined path src/dev_org/{spelled} (its files scatter; written as {new})"
                ] += 1
        if new == spelled:
            continue
        new_prefix = (_mapped_rel(prefix, plan) or _scattered(prefix, plan)) if prefix else ""
        start = _span(tail[0], starts)[0]
        end = _span(tail[-1], starts)[1]
        if new_prefix and not new.startswith(new_prefix + "/"):
            if not roots:
                summary.unresolved[f"joined path src/dev_org/{spelled} leaves its base folder {prefix}"] += 1
                continue
            start = _span(_chain(node)[0], starts)[0]
            rest = new.split("/")
            text = " / ".join([roots[0], *(f'"{p}"' for p in rest)])
        else:
            rest = new[len(new_prefix) + 1 :].split("/") if new_prefix else new.split("/")
            text = " / ".join(f'"{p}"' for p in rest)
        spans.append((start, end))
        if source[start:end] != text:
            edits.append((start, end, text))
            summary.counts["joined paths"] += 1
    return edits, spans


def _has_file(node: ast.AST) -> bool:
    return any(isinstance(n, ast.Name) and n.id == "__file__" for n in ast.walk(node))


def file_parents(
    tree: ast.Module, starts: list[int], plan: Plan, summary: Summary, rel: str
) -> list[tuple[int, int, str]]:
    """Edits that keep ``Path(__file__).parents[n]`` naming the same folder outside a file's own package.

    A file moves with its package, so a folder inside the package stays the
    same number of steps up; src/dev_org, src and the repository's root are
    now as many steps further as the package went down.
    """
    moved = _unit_of(rel, plan)
    if moved is None:
        return []
    old_file, unit_old, unit_new = moved
    delta = len(Path(unit_new).parts) - len(Path(unit_old).parts)
    if delta == 0:
        return []
    ancestors = [str(p) for p in (SRC / old_file).parents]
    outside = {str(SRC), str(SRC.parent), "."}
    inside = str(SRC / unit_old)
    chained = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == "parent"}
    edits = []
    for node in ast.walk(tree):
        steps = None
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Attribute)
            and node.value.attr == "parents"
            and _has_file(node.value)
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, int)
        ):
            steps = node.slice.value
        elif isinstance(node, ast.Attribute) and node.attr == "parent" and _has_file(node):
            count, inner = 1, node.value
            while isinstance(inner, ast.Attribute) and inner.attr == "parent":
                count, inner = count + 1, inner.value
            if id(node) in chained:
                continue  # not the outermost .parent of its chain
            steps = count - 1
        if steps is None or steps >= len(ancestors):
            continue
        target = ancestors[steps]
        if target == inside or target.startswith(inside + "/"):
            continue
        if target not in outside:
            summary.unresolved[
                f"{rel}: __file__ parent {target} is neither in its package nor above the package root"
            ] += 1
            continue
        if isinstance(node, ast.Subscript):
            edits.append((*_span(node.slice, starts), str(steps + delta)))
        else:
            end = _span(node, starts)[1]
            edits.append((end, end, ".parent" * delta))
        summary.counts["file parents"] += 1
    return edits


def _unit_of(rel: str, plan: Plan) -> tuple[str, str, str] | None:
    """For a moved file under src/dev_org, by its new path: its old path and the old and new unit."""
    if not rel.startswith(f"{SRC}/"):
        return None
    new = rel[len(str(SRC)) + 1 :]
    old = plan.reverse.get(new)
    if old is None:
        return None
    for unit_old, unit_new in plan.moves:
        if old == unit_old or old.startswith(unit_old + "/"):
            return old, unit_old, unit_new
    return None


def _string(old: str, plan: Plan, summary: Summary, *, in_test: bool) -> str:
    """One string literal with its names and paths pointed at the new places."""
    new = _inner_path(rewrite_text(old, plan, summary, kind="string"), plan, summary)
    return _measured_name(new, plan, summary) if in_test else new


def _measured_name(literal: str, plan: Plan, summary: Summary) -> str:
    """In a test, a string that is exactly a dotted measured module name, as ``"core.labels"``, renamed."""
    body = literal[1:-1] if literal[:1] in "\"'" and literal[-1:] == literal[:1] else ""
    if "." not in body or body not in plan.table or plan.table[body] == body:
        return literal
    summary.counts["measured names in tests"] += 1
    return literal[0] + plan.table[body] + literal[-1]


def _inner_path(literal: str, plan: Plan, summary: Summary) -> str:
    """A string that is exactly one moved file or folder below the package, pointed at its new place."""
    body = literal.strip("\"'")
    # A lone folder such as "agents/" is left alone: the profile names grouped entries that way.
    if literal[:1] not in "\"'" or not INNER.fullmatch(body) or "/" not in body.rstrip("/"):
        return literal
    rel = body.rstrip("/")
    if rel not in plan.files and rel not in plan.folders:
        return literal
    new = plan.files.get(rel) or plan.folders[rel]
    if new == rel:
        return literal
    summary.counts["package paths"] += 1
    return literal.replace(body, new + ("/" if body.endswith("/") else ""), 1)


def _after_dot(tokens: list[tokenize.TokenInfo], i: int) -> bool:
    return i > 0 and tokens[i - 1].string == "."


def relative_links(text: str, plan: Plan, summary: Summary, rel: str) -> str:
    """Keep a guide's ``../`` links that leave its package on the same file, one step further per folder."""
    moved = _unit_of(rel, plan)
    if moved is None:
        return text
    old_file, unit_old, unit_new = moved
    delta = len(Path(unit_new).parts) - len(Path(unit_old).parts)
    inside = len(Path(old_file).parts) - len(Path(unit_old).parts) - 1  # folders below the unit
    if delta == 0:
        return text

    def link(match: re.Match[str]) -> str:
        ups = match.group(1).count("../")
        if ups <= inside:
            return match.group(0)
        summary.counts["relative links"] += 1
        return match.group(0).replace(match.group(1), match.group(1) + "../" * delta, 1)

    return re.sub(r"\]\(((?:\.\./)+)", link, text)


def wrap_long_lines(old: str, new: str, summary: Summary) -> str:
    """Break a comment or docstring line the rewrite made longer than the line limit; report the rest."""
    before = set(old.splitlines())
    try:
        tree = ast.parse(new)
    except SyntaxError:
        return new
    prose: set[int] = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and body:
            first = body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                prose.update(range(first.lineno + 1, (first.end_lineno or first.lineno) + 1))
    lines = new.split("\n")
    out = []
    for number, line in enumerate(lines, start=1):
        if len(line) <= LINE_LIMIT or line in before:
            out.append(line)
            continue
        indent = line[: len(line) - len(line.lstrip())]
        comment = line.lstrip().startswith("#")
        cut = line.rfind(" ", len(indent) + 20, LINE_LIMIT + 1)
        if (comment or number in prose) and cut > 0:
            out += [line[:cut], indent + ("# " if comment else "") + line[cut + 1 :]]
            summary.counts["long lines wrapped"] += 1
        else:
            out.append(line)  # code is wrapped by the formatter; what is still long is reported after it
    return "\n".join(out)


# --------------------------------------------------------------------------- special files


def rewrite_profile(text: str, plan: Plan, summary: Summary) -> str:
    """Point the quality profile's module-to-layer map and sublevels at the new names (ADR-DEV-047)."""
    table = plan.table
    tree = ast.parse(text)
    starts = _offsets(text)
    edits: list[tuple[int, int, str]] = []

    def replace_const(node: ast.Constant, new: str) -> None:
        start = starts[node.lineno - 1] + node.col_offset
        end = starts[node.end_lineno - 1] + node.end_col_offset  # type: ignore[operator]
        edits.append((start, end, f'"{new}"'))
        summary.counts["profile names"] += 1

    for node in tree.body:
        target = node.targets[0] if isinstance(node, ast.Assign) else getattr(node, "target", None)
        name = getattr(target, "id", "")
        value = getattr(node, "value", None)
        if name == "_CLEAN_MEMBERS" and isinstance(value, ast.BinOp):
            _members_edits(value, table, replace_const, edits, starts)
        if name == "_CLEAN_SUBLEVELS":
            for const in ast.walk(value):  # type: ignore[arg-type]
                if isinstance(const, ast.Constant) and isinstance(const.value, str) and const.value in table:
                    replace_const(const, table[const.value])
    for start, end, new in sorted(edits, reverse=True):
        text = text[:start] + new + text[end:]
    # A module moved down into model/ that the map did not name is core-common by its folder now.
    opening = "_CLEAN_MEMBERS = {\n"
    if opening in text and '"model": "core-common"' not in text:
        text = text.replace(
            opening,
            opening
            + '    # The model layer is the core-common layer (ADR-DEV-047).\n    "model": "core-common",\n',
            1,
        )
        summary.counts["profile names"] += 1
    # The entry files are paths below the package, and the split commands folder moved too.
    for old, new in (
        (
            'entries: tuple[str, ...] = ("cli.py", "voice/plugin.py")',
            'entries: tuple[str, ...] = ("cli.py", "entries/voice/plugin.py")',
        ),
        (
            'split: tuple[str, ...] = ("core", "commands")',
            'split: tuple[str, ...] = ("core", "entries.commands")',
        ),
    ):
        if old in text:
            text = text.replace(old, new)
            summary.counts["profile names"] += 1
    return text


def _members_edits(value: ast.BinOp, table: dict[str, str], replace_const, edits, starts) -> None:  # noqa: ANN001
    """The member map's literal keys and its generated ``core.<name>`` keys, renamed."""
    literal, generated = value.left, value.right
    listed = set()
    if isinstance(literal, ast.Dict):
        listed = {k.value for k in literal.keys if isinstance(k, ast.Constant)}
        for key in literal.keys:
            if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
                continue
            if key.value in table:
                if table[key.value] != key.value:
                    replace_const(key, table[key.value])
            else:
                children = [
                    new for old, new in table.items() if old.startswith(key.value + ".") and old not in listed
                ]
                tops = {new.split(".")[0] for new in children}
                if len(tops) == 1 and tops != {key.value}:
                    replace_const(key, tops.pop())
    if isinstance(generated, ast.DictComp):
        # {f"core.{name}": layer for name in (...)} becomes dict.fromkeys((...), layer) over the new names.
        whole = _span(generated, starts)
        names = _span(generated.generators[0].iter, starts)
        layer = ast.unparse(generated.value)
        edits.append((whole[0], names[0], "dict.fromkeys(\n    "))
        edits.append((names[1], whole[1], f",\n    {layer},\n)"))
        for const in ast.walk(generated.generators[0].iter):
            if (
                isinstance(const, ast.Constant)
                and isinstance(const.value, str)
                and f"core.{const.value}" in table
            ):
                replace_const(const, table[f"core.{const.value}"])


def rewrite_pyproject(text: str, plan: Plan, summary: Summary) -> str:
    """Per-file settings of a folder whose files scatter, and the mypy exclusion, at the new folders."""
    lines = []
    for line in text.splitlines(keepends=True):
        match = re.match(r'^"src/dev_org/([\w/]+)/\*" = (.*)$', line.rstrip("\n"))
        if match and _mapped_rel(match.group(1), plan) is None:
            folder = match.group(1)
            parents = {
                str(Path(new).parent) for old, new in plan.files.items() if str(Path(old).parent) == folder
            }
            targets = sorted(t for t in parents if not any(t.startswith(o + "/") for o in parents))
            lines += [f'"src/dev_org/{t}/*" = {match.group(2)}\n' for t in targets]
            summary.counts["paths"] += len(targets)
            continue
        lines.append(line)
    text = "".join(lines)

    def exclusion(match: re.Match[str]) -> str:
        kept = [p.rstrip("/") for p in match.group(1).split("|")]
        new = "|".join(_mapped_rel(p, plan) or p for p in kept)
        summary.counts["paths"] += 1
        return "^src/dev_org/(?!" + "|".join(f"{p}/" for p in new.split("|")) + ").*/tests/"

    return re.sub(r"\^src/dev_org/\(\?!([\w/|]+)\)\.\*/tests/", exclusion, text)


# --------------------------------------------------------------------------- new folders


def add_inits(summary: Summary) -> list[Path]:
    """An ``__init__.py`` with its purpose in every new Python folder under the layers."""
    made = []
    for layer in LAYERS:
        root = SRC / layer
        if not root.is_dir():
            continue
        for folder in sorted([root, *[p for p in root.rglob("*") if p.is_dir()]]):
            skipped = "__pycache__" in folder.parts or "tests" in folder.parts
            if skipped or (folder / "__init__.py").exists():
                continue
            if not any(folder.rglob("*.py")):
                continue
            rel = folder.relative_to(SRC)
            purpose = _purpose(rel)
            (folder / "__init__.py").write_text(f'"""{purpose}"""\n')
            made.append(folder / "__init__.py")
    summary.counts["init files added"] += len(made)
    return made


def _purpose(rel: Path) -> str:
    parts = rel.parts
    if len(parts) == 1:
        return LAYERS[parts[0]]
    if parts[1:] and not parts[2:] and parts[1] in DOMAINS.get(parts[0], {}):
        return DOMAINS[parts[0]][parts[1]]
    return f"The {parts[-1].replace('_', ' ')} part of {'/'.join(parts[:-1])} (ADR-DEV-047)."


def _targets(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names if a.name.startswith(PACKAGE + "."))
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            module = node.module or ""
            if module == PACKAGE or module.startswith(PACKAGE + "."):
                found.update(f"{module}.{a.name}" for a in node.names)
    return found


def add_domain_modules(summary: Summary) -> list[Path]:
    """A ``module.toml`` per new domain folder: its purpose and what its code may import.

    The sibling domains are the ones its code imports today that sit earlier
    in the layer's domain order; an import against the order is left out and
    reported, since ADR-DEV-047 fixes those edges apart. The lower layers the
    code reads are listed too, as the module check reads every import.
    """
    made = []
    for rank, (layer, domains) in enumerate(DOMAINS.items()):
        order = list(domains)
        for index, domain in enumerate(order):
            folder = SRC / layer / domain
            toml = folder / "module.toml"
            if not folder.is_dir() or toml.exists():
                continue
            own = f"{PACKAGE}.{layer}.{domain}"
            uses: set[str] = set()
            for path in sorted(folder.rglob("*.py")):
                if "tests" in path.relative_to(folder).parts:
                    continue
                for target in _targets(path):
                    use = _use_of(target, own, layer, rank, order, index, summary, path)
                    if use:
                        uses.add(use)
            lines = [
                f"# {domains[domain]}",
                "# A domain folder of ADR-DEV-047. It may import a sibling domain of its layer only",
                "# when it is listed under uses, and the siblings listed sit earlier in the layer's",
                "# domain order; the lower layers it reads are listed as well.",
                "",
                "[module]",
                f'name = "{own}"',
                f'purpose = "{domains[domain]}"',
                "uses = [",
                *[f'    "{u}",' for u in sorted(uses)],
                "]",
                "",
            ]
            toml.write_text("\n".join(lines))
            made.append(toml)
            guide = folder / "AGENTS.md"
            if not guide.exists():
                guide.write_text(
                    f"# {layer}/{domain}\n\n## What it is for\n\n{domains[domain]}\n\n"
                    f"A domain folder of the {layer} layer (ADR-DEV-047). Its `module.toml` lists the\n"
                    "sibling domains and lower layers its code may import; each folder inside it keeps\n"
                    "its own guide.\n"
                )
                made.append(guide)
    summary.counts["domain module.toml and guide files added"] += len(made)
    return made


def _use_of(
    target: str, own: str, layer: str, rank: int, order: list[str], index: int, summary: Summary, path: Path
) -> str | None:
    if target == own or target.startswith(own + "."):
        return None
    parts = target.split(".")[1:]
    if not parts or parts[0] not in LAYERS:
        return f"{PACKAGE}.{parts[0]}" if parts else None
    other_rank = list(LAYERS).index(parts[0])
    if other_rank > rank:
        summary.unresolved[f"upward import {path.relative_to(SRC)} -> {target}"] += 1
        return None
    domain = (
        parts[1] if len(parts) > 1 and (SRC / parts[0] / parts[1]).is_dir() and parts[1] != "tests" else None
    )
    if domain is None:
        return ".".join([PACKAGE, *parts[:2]])
    name = f"{PACKAGE}.{parts[0]}.{domain}"
    if other_rank == rank and domain in order and order.index(domain) > index:
        summary.unresolved[f"sideways against the order {layer}/{order[index]} -> {layer}/{domain}"] += 1
        return None
    return name


# --------------------------------------------------------------------------- the run


def tracked_under_src() -> list[str]:
    """Every tracked file under src/dev_org, relative to it."""
    return [str(Path(p).relative_to(SRC)) for p in git("ls-files", "-z", str(SRC)).split("\0") if p]


def is_moved() -> bool:
    """True when the layer folders exist and the old flat core is gone: the move has been made."""
    return all((SRC / layer).is_dir() for layer in LAYERS) and not TABLE_OLD.exists()


def move(plan: Plan, summary: Summary, trailers: list[str]) -> None:
    """``git mv`` every module, one commit per layer folder, with no other change in those commits."""
    by_layer: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for old, new in plan.moves:
        by_layer[new.split("/")[0]].append((old, new))
    for layer in [*LAYERS, *sorted(set(by_layer) - set(LAYERS))]:
        moves = by_layer.get(layer, [])
        if not moves:
            continue
        # A package that moves into a folder of its own name goes first, through a temporary name.
        nested = [(o, n) for o, n in moves if n.startswith(o + "/")]
        rest = sorted((m for m in moves if m not in nested), key=lambda m: (m[1].count("/"), m[1]))
        for old, new in nested:
            parking = f"{old}__moving"
            git("mv", str(SRC / old), str(SRC / parking))
            (SRC / new).parent.mkdir(parents=True, exist_ok=True)
            git("mv", str(SRC / parking), str(SRC / new))
        for old, new in rest:
            (SRC / new).parent.mkdir(parents=True, exist_ok=True)
            git("mv", str(SRC / old), str(SRC / new))
        summary.moved_entries += len(moves)
        message = (
            f"refactor: Move the {layer} layer's modules into src/dev_org/{layer}/\n\n"
            "ADR-DEV-047 puts every module in a layer folder and a domain folder, so the\n"
            "path shows what it may import. This commit only renames files, with git mv,\n"
            "so each file's history follows it; the imports are rewritten afterwards.\n"
        )
        commit(message, trailers)
    # A vacated folder keeps only ignored byte code; take it away.
    for folder in sorted({str(Path(o).parent) for o, _ in plan.moves}, key=len, reverse=True):
        _drop_if_empty(SRC / folder)
    for old, _ in plan.moves:
        _drop_if_empty(SRC / old)


def _drop_if_empty(folder: Path) -> None:
    if not folder.is_dir() or folder == SRC:
        return
    if all(p.name == "__pycache__" or "__pycache__" in p.parts for p in folder.rglob("*")):
        shutil.rmtree(folder)


def commit(message: str, trailers: list[str]) -> None:
    """Commit what is staged, with the trailers the caller asks for."""
    if trailers:
        message = message.rstrip("\n") + "\n\n" + "\n".join(trailers) + "\n"
    git("commit", "-q", "-m", message, capture=True)


def rewrite(plan: Plan, summary: Summary) -> list[str]:
    """Rewrite every tracked text file that names a moved module or path; the changed files."""
    changed = []
    for rel in git("ls-files", "-z").split("\0"):
        path = Path(rel)
        if not rel or not path.is_file() or rel == str(ME) or rel.startswith(SKIP_PREFIXES):
            continue
        if path.name == "renames.toml" or (
            path.suffix not in TEXT_SUFFIXES and ".githooks" not in path.parts
        ):
            continue
        try:
            old = path.read_text()
        except UnicodeDecodeError:
            continue
        is_profile = path.name == "profile.py" and "_CLEAN_MEMBERS" in old
        if "dev_org" not in old and not is_profile:
            continue
        if path.suffix == ".py":
            new = rewrite_python(old, plan, summary, rel)
            new = rewrite_profile(new, plan, summary) if is_profile else new
            new = wrap_long_lines(old, new, summary)
        else:
            kind = "config" if path.suffix in {".toml", ".json", ".yml", ".yaml"} else "text"
            new = rewrite_pyproject(old, plan, summary) if rel == "pyproject.toml" else old
            new = rewrite_text(new, plan, summary, kind=kind)
            new = relative_links(new, plan, summary, rel) if path.suffix == ".md" else new
        if new != old:
            path.write_text(new)
            changed.append(rel)
    summary.files_changed.update(changed)
    return changed


def tidy(python_files: list[str], summary: Summary) -> None:
    """Sort the imports and format the Python files the rewrite touched, as the checks want them."""
    if not python_files:
        return
    steps = (
        # A split import can leave a name used only in annotations outside the type-checking block.
        ["check", "--select", "TC001,TC002,TC003", "--fix", "--unsafe-fixes", "--quiet"],
        ["check", "--select", "I", "--fix", "--quiet"],
        ["format", "--quiet"],
    )
    for args in steps:
        done = subprocess.run(
            ["uv", "run", "--quiet", "ruff", *args, "--force-exclude", *python_files],
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode not in (0, 1):
            summary.notes.append(f"ruff {args[0]} failed: {done.stderr.strip()[:200]}")
    done = subprocess.run(
        [
            "uv",
            "run",
            "--quiet",
            "ruff",
            "check",
            "--select",
            "E501",
            "--force-exclude",
            "--output-format",
            "concise",
            *python_files,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    for line in done.stdout.splitlines():
        if ": E501 " in line:
            summary.unresolved[f"line still too long: {line.split(': E501')[0]}"] += 1


def report(summary: Summary) -> None:
    """Print what the run did and what it could not resolve."""
    print(f"entries moved with git mv: {summary.moved_entries} ({summary.moved_files} files)")
    for kind, count in sorted(summary.counts.items()):
        print(f"{kind}: {count}")
    print(f"files rewritten: {len(summary.files_changed)}")
    for note in summary.notes:
        print(f"note: {note}")
    if summary.unresolved:
        print(f"could not resolve ({sum(summary.unresolved.values())}):")
        for what, count in sorted(summary.unresolved.items()):
            print(f"  {what}" + (f" (x{count})" if count > 1 else ""))


def main(argv: list[str]) -> int:
    """Check, move, rewrite and report."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--commit", action="store_true", help="commit the rewrite too")
    parser.add_argument("--trailer", action="append", default=[], help="a line to end every commit with")
    args = parser.parse_args(argv)
    if not (SRC.is_dir() and Path("pyproject.toml").is_file()):
        print("run this from the repository's root", file=sys.stderr)
        return 2
    if is_moved():
        print("the tree is already moved; nothing to do")
        return 0
    if git("status", "--porcelain", "--untracked-files=all").strip():
        print("the working tree is not clean; commit or remove the changes first", file=sys.stderr)
        return 2
    table = read_table(TABLE_OLD)
    tracked = tracked_under_src()
    problems = problems_of(table, tracked)
    if problems:
        print("the rename table cannot be applied:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 2
    plan = build_plan(table, tracked)
    summary = Summary(moved_files=sum(1 for old, new in plan.files.items() if old != new))
    move(plan, summary, args.trailer)
    inits = add_inits(summary)
    changed = rewrite(plan, summary)
    domain_tomls = add_domain_modules(summary)
    python = sorted({*(c for c in changed if c.endswith(".py")), *(str(p) for p in inits)})
    tidy(python, summary)
    git("add", "-A")
    if args.commit:
        message = (
            "refactor: Point every import and path at the layer folders\n\n"
            "The modules moved into the layer and domain folders of ADR-DEV-047 in the\n"
            "commits before this one. This one rewrites each import, quoted module name\n"
            "and src/dev_org path from the rename table, and adds each new folder's\n"
            f"__init__.py and each domain folder's module.toml ({len(domain_tomls)} of them).\n"
        )
        commit(message, args.trailer)
    report(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
