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

#: Tracked files the rewrite leaves alone: dated records, the history, the kept test evidence,
#: the table itself, this script and its recorded fixups, which are written against the moved tree.
SKIP_PREFIXES = ("CHANGELOG.md", "docs/changelog/", "evidence/", "scripts/folder_move_fixups/")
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
    ".puml",
    ".mmd",
}
#: Files without a suffix that name modules by path: the recorded test times.
TEXT_NAMES = {".test_durations"}
#: Decision records keep their words; only a path to a file that moved is pointed at its new place,
#: since a record names the test that enforces it.
RECORDS = "decisions/"

DOTTED = re.compile(r"(?<![\w.])dev_org(?:\.[A-Za-z_]\w*)+")
LINE_LIMIT = 110
PATH = re.compile(r"(?:(?<=\.\./)|(?<![\w/.]))(?:src/dev_org(?:/[\w.\-]+)*|dev_org(?:/[\w.\-]+)+)/?")
#: A string that is one path below the package, as ``"commands/audit.py"`` or ``"providers/"``.
INNER_IN_TEXT = re.compile(r"(?<![\w/.\-])[a-z_]+(?:/[\w\-]+)*/[\w\-]+(?:\.py|/)?(?![\w/\-]|\.\w)")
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
    #: Sideways imports against the domain order, as ``layer/a -> layer/b``, counted by import.
    against: Counter[str] = field(default_factory=Counter)
    #: Imports into a higher layer, as ``file: target`` below the package.
    upward: set[str] = field(default_factory=set)
    #: Sideways pairs, in the domain order, from a folder the move leaves without uses.
    unlisted: set[str] = field(default_factory=set)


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
    #: For each module by its old dotted name, the module-level names it sets to folders below the package.
    anchors: dict[str, dict[str, str]] = field(default_factory=dict)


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


#: The new place of a path under src/dev_org, for the script that carries an old branch across the move.
mapped_rel = _mapped_rel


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
        if new is None and not match.group(0).endswith((".py", "/")):
            new = _mapped_rel(rel, plan)  # a folder or a module named without its suffix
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
    in_test = "tests" in Path(rel).parts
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
    items = ItemEdits()
    fake, real = fake_scopes(tree, starts) if in_test else ([], [])
    for found_edits, found_spans in (
        path_joins(tree, text, starts, plan, summary, in_test=in_test, items=items),
        dotted_templates(tree, text, starts, plan, summary, items, rel, fake),
    ):
        edits += found_edits
        spans += found_spans
    spans += [(start, end) for start, (end, _, _) in items.edits.items()]
    if in_test:
        found_edits, found_spans = one_word_names(tree, starts, plan, summary, fake + spans)
        edits += found_edits
        spans += found_spans
    for start, (end, new, _why) in items.edits.items():
        if start in items.clashes:
            summary.unresolved[f"{rel}: a listed item is used both as a path and as a dotted name"] += 1
        else:
            edits.append((start, end, new))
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
            sample = any(a <= start < b for a, b in fake) and not any(a <= start < b for a, b in real)
            if sample:
                summary.counts["strings left in sample trees"] += 1
                i += 1
                continue
            end = starts[tok.end[0] - 1] + tok.end[1]
            new = _string(text[start:end], plan, summary, in_test=in_test, rel=rel)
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


def _joined(
    node: ast.expr, known: dict[str, str], real_names: set[str] | None, imports: dict[str, str], plan: Plan
) -> tuple[str, str, list[ast.Constant], Anchor | None] | None:
    """A join under src/dev_org: its base folder, its path, its strings after the base, and its anchor.

    The base is a name this file set to a folder under src/dev_org, a
    package's ``resources.files``, ``Path(module.__file__)`` walked up, or the
    strings "src" / "dev_org" inside the join itself after a real base.
    """
    base, rights = _chain(node)
    strings = _strings(rights)
    values = [str(c.value) for c in strings]
    anchor = None
    attribute = (
        f"{base.value.id}.{base.attr}"
        if isinstance(base, ast.Attribute) and isinstance(base.value, ast.Name)
        else None
    )
    if isinstance(base, ast.Name) and base.id in known:
        prefix, tail = known[base.id], strings
    elif attribute is not None and attribute in known:
        prefix, tail = known[attribute], strings
    elif _package_files(base) is not None:
        prefix, tail = str(_package_files(base)), strings
    elif (anchor := _anchor(base, imports, plan)) is not None:
        prefix, tail = anchor.old_dir, strings
    elif (
        "dev_org" in values
        and values.index("dev_org") > 0
        and values[values.index("dev_org") - 1] == "src"
        and _real_base(base, real_names)
    ):
        cut = values.index("dev_org") + 1
        prefix, tail = "", strings[cut:]
    else:
        return None
    spelled = "/".join(p for p in [prefix, *(str(c.value) for c in tail)] if p)
    return prefix, spelled, tail, anchor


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


def known_folders(
    tree: ast.Module, plan: Plan, real_names: set[str] | None, imports: dict[str, str], *, everywhere: bool
) -> tuple[dict[str, str], dict[str, str]]:
    """The names a file sets to a folder below the package, before the move and (for an anchor) after it.

    A name imported from another module that sets it counts too, as does
    ``rules.CORE`` for ``from tests import test_architecture as rules``.
    """
    known: dict[str, str] = {}
    known_new: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for alias in node.names:
                local = alias.asname or alias.name
                if alias.name in plan.anchors.get(node.module, {}):
                    known[local] = plan.anchors[node.module][alias.name]
                for name, rel in plan.anchors.get(f"{node.module}.{alias.name}", {}).items():
                    known[f"{local}.{name}"] = rel
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    for name, rel in plan.anchors.get(alias.name, {}).items():
                        known[f"{alias.asname}.{name}"] = rel
    nodes = ast.walk(tree) if everywhere else iter(tree.body)
    for node in nodes:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            rights = _chain(node.value)[1]
            if not rights:
                anchor = _anchor(node.value, imports, plan)
                if anchor is not None:
                    known[node.targets[0].id] = anchor.old_dir
                    known_new[node.targets[0].id] = anchor.new_dir
                continue
            whole = len(_strings(rights)) == len(rights)
            found = _joined(node.value, known, real_names, imports, plan) if whole else None
            if found is not None:
                known[node.targets[0].id] = found[1]
    return known, known_new


def module_anchors(plan: Plan) -> None:
    """Fill in which module-level names each module sets to a folder below the package, for its importers."""
    for rel in git("ls-files", "-z", "*.py").split("\0"):
        if not rel or not Path(rel).is_file():
            continue
        if rel.startswith(f"{SRC}/"):
            old = plan.reverse.get(rel[len(str(SRC)) + 1 :])
            if old is None:
                continue
            parts = Path(old).with_suffix("").parts
            dotted = ".".join([PACKAGE, *(parts[:-1] if parts[-1] == "__init__" else parts)])
        elif rel.startswith("tests/"):
            dotted = ".".join(Path(rel).with_suffix("").parts)
        else:
            continue
        text = Path(rel).read_text()
        if '"dev_org"' not in text and "__file__" not in text:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        in_test = "tests" in Path(rel).parts
        real_names = _module_names(tree) if in_test else None
        known, known_new = known_folders(
            tree, plan, real_names, _imported_modules(tree, plan), everywhere=False
        )
        # A name for the moved module's own folder means a new place; only fixed folders travel.
        mine = {name: rel for name, rel in known.items() if "." not in name and name not in known_new}
        if mine:
            plan.anchors[dotted] = mine


def path_joins(
    tree: ast.Module,
    source: str,
    starts: list[int],
    plan: Plan,
    summary: Summary,
    *,
    in_test: bool,
    items: ItemEdits,
) -> tuple[list[tuple[int, int, str]], list[tuple[int, int]]]:
    """Edits for paths under src/dev_org joined part by part, as ``ROOT / "src" / "dev_org" / "x.py"``.

    A join that ends in a name taken from a list, as ``SRC / "commands" /
    f"{name}.py"``, has the list's items pointed at their new places too; in a
    test, a join from a temporary folder or a parameter is a sample and stays.
    """
    real_names = _module_names(tree) if in_test else None
    imports = _imported_modules(tree, plan)
    known, known_new = known_folders(tree, plan, real_names, imports, everywhere=True)
    roots = [name for name, rel in known.items() if rel == "" and known_new.get(name, "") == ""]
    found_bindings, assigned = bindings(tree), _assigned(tree)
    inner = {id(n.left) for n in ast.walk(tree) if isinstance(n, ast.BinOp)}
    edits: list[tuple[int, int, str]] = []
    spans: list[tuple[int, int]] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)) or id(node) in inner:
            continue
        found = _joined(node, known, real_names, imports, plan)
        if found is None:
            continue
        prefix, spelled, tail, anchor = found
        base, rights = _chain(node)
        variable = rights[len(_strings(rights))] if len(rights) > len(_strings(rights)) else None
        new = _mapped_rel(spelled, plan)
        if new is None:
            new = _scattered(spelled, plan)
            if new != spelled:
                summary.unresolved[
                    f"joined path src/dev_org/{spelled} (its files scatter; written as {new})"
                ] += 1
        edit: tuple[int, int, str] | None = None
        if anchor is not None:
            if new != spelled or anchor.new_file != anchor.old_file:
                start = _span(base, starts)[0]
                end = _span(tail[-1], starts)[1] if tail else _span(base, starts)[1]
                text = _to_package_root(anchor, source, starts) + "".join(
                    f' / "{p}"' for p in new.split("/") if p
                )
                edit = (start, end, text)
        elif tail and new != spelled:
            if isinstance(base, ast.Name) and base.id in known_new:
                new_prefix = known_new[base.id]
            else:
                new_prefix = (_mapped_rel(prefix, plan) or _scattered(prefix, plan)) if prefix else ""
            start = _span(tail[0], starts)[0]
            end = _span(tail[-1], starts)[1]
            if new_prefix and not new.startswith(new_prefix + "/"):
                if not roots:
                    summary.unresolved[
                        f"joined path src/dev_org/{spelled} leaves its base folder {prefix}"
                    ] += 1
                    continue
                start = _span(base, starts)[0]
                text = " / ".join([roots[0], *(f'"{p}"' for p in new.split("/"))])
            else:
                rest = new[len(new_prefix) + 1 :].split("/") if new_prefix else new.split("/")
                text = " / ".join(f'"{p}"' for p in rest)
            edit = (start, end, text)
        elif not tail and not anchor:
            new = known_new.get(base.id, new) if isinstance(base, ast.Name) else new
        shape = _template(variable) if variable is not None else None
        if shape is not None:
            var, pre, post = shape
            listed = listed_paths(var, pre, post, spelled, new, found_bindings, assigned, plan)
            if listed is None and anchor is None:
                # The listed items land in several folders: name each from the package's root.
                listed = listed_paths(var, pre, post, spelled, "", found_bindings, assigned, plan)
                base_new = known_new.get(base.id, "") if isinstance(base, ast.Name) else ""
                base_new = base_new or (
                    (_mapped_rel(prefix, plan) or _scattered(prefix, plan)) if prefix else ""
                )
                if listed is not None and not base_new and tail:
                    edit = (_span(tail[0], starts)[0], _span(variable, starts)[0], "")
                elif listed is not None and base_new:
                    # Walk the base up to the package's root, as far as the base itself moved down.
                    up = len(Path(base_new).parts)
                    start, end = _span(base, starts)
                    parent = ".parent" if up == 1 else f".parents[{up - 1}]"
                    edit = (start, _span(variable, starts)[0], f"{source[start:end]}{parent} / ")
            if listed is None:
                summary.unresolved[
                    f"joined path src/dev_org/{spelled}/{pre}{{{var}}}{post}: "
                    "its listed items fit no one folder"
                ] += 1
            for item, text in listed or []:
                if text != item.value:
                    items.add(item, f'"{text}"', "path", starts)
                    summary.counts["listed paths"] += 1
        if edit is not None:
            spans.append(edit[:2])
            if source[edit[0] : edit[1]] != edit[2]:
                edits.append(edit)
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


def _string(old: str, plan: Plan, summary: Summary, *, in_test: bool, rel: str = "") -> str:
    """One string literal with its names and paths pointed at the new places."""
    snippet = _snippet(old, plan, summary, rel)
    if snippet is not None:
        return snippet
    new = _inner_path(rewrite_text(old, plan, summary, kind="string"), plan, summary)
    return _measured_name(new, plan, summary) if in_test else new


def _snippet(literal: str, plan: Plan, summary: Summary, rel: str) -> str | None:
    """A string that holds Python source importing dev_org, with its imports rewritten as code; else None."""
    match = re.fullmatch(r"([rRuU]?)('\'\'|\"\"\"|'|\")(.*)\2", literal, re.DOTALL)
    if match is None or not SNIPPET.search(match.group(3)):
        return None
    prefix, quote, body = match.groups()
    escaped = "\n" not in body and "\\n" in body
    code = body.replace("\\n", "\n") if escaped else body
    if "\\" in code and not prefix:
        return None
    try:
        ast.parse(code)
    except SyntaxError:
        return None
    new = rewrite_python(code, plan, summary, f"{rel}:snippet")
    if new == code:
        return literal
    summary.counts["source in strings"] += 1
    return prefix + quote + (new.replace("\n", "\\n") if escaped else new) + quote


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
    summaries: set[int] = set()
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
                if first.lineno == first.end_lineno:
                    summaries.add(first.lineno)
    lines = new.split("\n")
    out = []
    for number, line in enumerate(lines, start=1):
        if len(line) <= LINE_LIMIT or line in before:
            out.append(line)
            continue
        split = _split_summary(line) if number in summaries else None
        if split is not None:
            out += split
            summary.counts["long lines wrapped"] += 1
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


# --------------------------------------------------------------------------- tests with trees of their own

#: Calls that write a file or a folder: a test function that makes one builds a tree of its own.
WRITERS = frozenset({"write_text", "write_bytes", "mkdir", "touch", "copytree", "symlink_to", "copyfile"})
#: The pytest fixtures that hand a test a temporary folder.
TMP_NAMES = frozenset({"tmp_path", "tmpdir", "tmp_path_factory"})
#: Calls whose first argument names real code even inside such a test, as a mock target does.
REAL_CALLS = frozenset(
    {"setattr", "delattr", "patch", "import_module", "find_spec", "run_module", "__import__"}
)
#: Python source in a string: an import of dev_org, or an import on a later line.
SNIPPET = re.compile(r"^\s*(?:from|import)\s+dev_org\b|(?:\n|\\n)\s*(?:from|import)\s+\w", re.MULTILINE)
#: A key that spells a file or a folder of a sample tree.
TREE_KEY = re.compile(r"[\w.\-]+(?:/[\w.\-]+)*\.(?:py|toml|md|json)|[\w.\-]+/[\w./\-]*")


def _callee(call: ast.Call) -> str:
    func = call.func
    if isinstance(func, ast.Attribute):
        return func.attr
    return func.id if isinstance(func, ast.Name) else ""


def _functions(tree: ast.AST) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _whole_span(node: ast.FunctionDef | ast.AsyncFunctionDef, starts: list[int]) -> tuple[int, int]:
    """A function's span with its decorators, where a parametrized sample sits."""
    first = min([d.lineno for d in node.decorator_list] + [node.lineno])
    return starts[first - 1], _span(node, starts)[1]


def _is_snippet(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return bool(SNIPPET.search(node.value))
    if isinstance(node, ast.JoinedStr):
        return any(_is_snippet(v) for v in node.values)
    return False


def _is_tree_spec(value: ast.AST) -> bool:
    """A literal that spells the files of a sample tree: a dict keyed by paths to source, or source."""
    if isinstance(value, ast.Dict):
        keys = [k for k in value.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)]
        if (
            not keys
            or len(keys) != len(value.keys)
            or not all(TREE_KEY.fullmatch(str(k.value)) for k in keys)
        ):
            return False
        # An allow-list keyed by real paths holds reasons or counts; a sample tree holds source.
        return all(
            (isinstance(v, ast.Constant) and isinstance(v.value, str) and (v.value == "" or _is_snippet(v)))
            or isinstance(v, (ast.Name, ast.JoinedStr, ast.BinOp))
            for v in value.values
        )
    return _is_snippet(value)


def fake_scopes(tree: ast.Module, starts: list[int]) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """In a test file: the spans of code that build a sample tree, and the strings there that name real code.

    A function that writes files, hands its temporary folder to a helper,
    calls a function that does either, or takes one as a fixture, builds its
    own tree; so does a module-level literal that spells
    one. Their strings name that sample, not the real package, and stay as
    they are. A mock target or an import by name inside them is real code.
    """
    functions = _functions(tree)
    calls = {id(f): {_callee(c) for c in ast.walk(f) if isinstance(c, ast.Call)} for f in functions}
    # A helper handed the temporary folder itself, as ``_tree(tmp_path, {...})``, builds a tree there.
    handed = {
        id(f)
        for f in functions
        for c in ast.walk(f)
        if isinstance(c, ast.Call)
        and _callee(c) not in {"str", "Path", "setenv", "chdir", "fspath"}
        and any(isinstance(a, ast.Name) and a.id in TMP_NAMES for a in c.args)
    }
    writers = {f.name for f in functions if calls[id(f)] & WRITERS or id(f) in handed}
    while True:
        more = {f.name for f in functions if calls[id(f)] & writers} - writers
        if not more:
            break
        writers |= more
    spans = []
    for f in functions:
        params = {a.arg for a in (*f.args.posonlyargs, *f.args.args, *f.args.kwonlyargs)}
        if f.name in writers or params & writers:
            spans.append(_whole_span(f, starts))
    for node in tree.body:
        value = node.value if isinstance(node, (ast.Assign, ast.AnnAssign)) else None
        if value is not None and _is_tree_spec(value):
            spans.append(_span(node, starts))
    real = [
        _span(n.args[0], starts)
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and _callee(n) in REAL_CALLS and n.args
    ]
    return spans, real


def _module_names(tree: ast.Module) -> set[str]:
    """The names a test file binds at module level, and the upper-case names it imports: real anchors."""
    names: set[str] = set()
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
        names |= {t.id for t in targets if isinstance(t, ast.Name)}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names |= {a.asname or a.name for a in node.names if (a.asname or a.name).isupper()}
    return names


def _real_base(base: ast.expr, real_names: set[str] | None) -> bool:
    """Whether the base of a path join is the real checkout, not a temporary or a parameter."""
    if real_names is None:
        return True
    found = {n.id for n in ast.walk(base) if isinstance(n, ast.Name)}
    if found & TMP_NAMES:
        return False
    if isinstance(base, ast.Name):
        return base.id in real_names
    anchored = any(
        (isinstance(n, ast.Name) and n.id == "__file__")
        or (isinstance(n, ast.Attribute) and n.attr in {"__file__", "cwd"})
        for n in ast.walk(base)
    )
    return anchored or bool(found & real_names)


def _imported_modules(tree: ast.Module, plan: Plan) -> dict[str, str]:
    """Each name a file binds to a dev_org module, with the module's old dotted name ('' for the package)."""
    found: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == PACKAGE and alias.asname is None:
                    found[PACKAGE] = ""
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            module = node.module
            if module != PACKAGE and not module.startswith(PACKAGE + "."):
                continue
            base = module.removeprefix(PACKAGE).removeprefix(".")
            for alias in node.names:
                full = f"{base}.{alias.name}" if base else alias.name
                if full in plan.old_modules:
                    found[alias.asname or alias.name] = full
    return found


def _module_file(dotted: str, plan: Plan) -> str | None:
    rel = dotted.replace(".", "/")
    for candidate in (f"{rel}.py", f"{rel}/__init__.py") if rel else ("__init__.py",):
        if candidate in plan.files:
            return candidate
    return None


@dataclass
class Anchor:
    """``Path(module.__file__)`` and the folder above it that a join starts from."""

    call: ast.expr
    old_file: str
    old_dir: str
    new_dir: str
    new_file: str


def _anchor(node: ast.expr, imports: dict[str, str], plan: Plan) -> Anchor | None:
    """For ``Path(module.__file__).parent...``: the folder it names, before and after the move."""
    steps = 0
    while True:
        if isinstance(node, ast.Attribute) and node.attr == "parent":
            steps, node = steps + 1, node.value
        elif (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Attribute)
            and node.value.attr == "parents"
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, int)
        ):
            steps, node = steps + node.slice.value + 1, node.value.value
        else:
            break
    call = node
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "resolve":
        node = node.func.value
    if not (isinstance(node, ast.Call) and len(node.args) == 1) or steps == 0:
        return None
    arg = node.args[0]
    if not (isinstance(arg, ast.Attribute) and arg.attr == "__file__" and isinstance(arg.value, ast.Name)):
        return None
    dotted = imports.get(arg.value.id)
    old_file = None if dotted is None else _module_file(dotted, plan)
    if old_file is None:
        return None
    old_parents, new_file = Path(old_file).parents, plan.files[old_file]
    new_parents = Path(new_file).parents
    if steps > len(old_parents) or steps > len(new_parents):
        return None
    old_dir, new_dir = str(old_parents[steps - 1]), str(new_parents[steps - 1])
    return Anchor(
        call, old_file, "" if old_dir == "." else old_dir, "" if new_dir == "." else new_dir, new_file
    )


def _to_package_root(anchor: Anchor, source: str, starts: list[int]) -> str:
    """The anchor's call, walked up to src/dev_org from the module's new place."""
    start, end = _span(anchor.call, starts)
    up = len(Path(anchor.new_file).parts)
    return source[start:end] + (".parent" if up == 1 else f".parents[{up - 1}]")


# --------------------------------------------------------------------------- names taken from a list


def _assigned(tree: ast.Module) -> dict[str, ast.expr]:
    found: dict[str, ast.expr] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found[target.id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            found[node.target.id] = node.value
    return found


#: How many names and calls a list is followed through.
MAX_DEPTH = 4


def _elements(
    expr: ast.expr, assigned: dict[str, ast.expr], index: int | None, depth: int = 0
) -> list[ast.expr]:
    """The literal items a loop over ``expr`` takes (the ``index``-th of each tuple), by names and calls."""
    if depth > MAX_DEPTH:
        return []
    if isinstance(expr, ast.Name):
        return _elements(assigned[expr.id], assigned, index, depth + 1) if expr.id in assigned else []
    if isinstance(expr, ast.Call):
        name = _callee(expr)
        if name in {"sorted", "tuple", "list", "set", "frozenset", "reversed"} and expr.args:
            return _elements(expr.args[0], assigned, index, depth + 1)
        if name in {"items", "keys", "values"} and isinstance(expr.func, ast.Attribute):
            inner = expr.func.value
            inner = assigned.get(inner.id, inner) if isinstance(inner, ast.Name) else inner
            if isinstance(inner, ast.Dict):
                if name == "keys" or (name == "items" and index == 0):
                    return [k for k in inner.keys if k is not None]
                if name == "values" or (name == "items" and index == 1):
                    return list(inner.values)
            return []
        return []
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
        return _elements(expr.left, assigned, index, depth + 1) + _elements(
            expr.right, assigned, index, depth + 1
        )
    if isinstance(expr, ast.Dict):
        return [k for k in expr.keys if k is not None] if index in (None, 0) else []
    if isinstance(expr, (ast.Tuple, ast.List, ast.Set)):
        found: list[ast.expr] = []
        for item in expr.elts:
            if isinstance(item, ast.Starred):
                found += _elements(item.value, assigned, index, depth + 1)
            elif index is None:
                found.append(item)
            elif isinstance(item, (ast.Tuple, ast.List)) and len(item.elts) > index:
                found.append(item.elts[index])
            elif isinstance(item, ast.Call) and _callee(item) == "param" and len(item.args) > index:
                found.append(item.args[index])
        return found
    return []


def bindings(tree: ast.Module) -> dict[str, list[tuple[ast.expr, int | None]]]:
    """Each loop variable and parametrized argument of a file, with what it iterates over."""
    found: dict[str, list[tuple[ast.expr, int | None]]] = defaultdict(list)

    def bind(target: ast.expr, iterable: ast.expr) -> None:
        if isinstance(target, ast.Name):
            found[target.id].append((iterable, None))
        elif isinstance(target, ast.Tuple):
            for i, item in enumerate(target.elts):
                if isinstance(item, ast.Name):
                    found[item.id].append((iterable, i))

    for node in ast.walk(tree):
        if isinstance(node, (ast.For, ast.comprehension)):
            bind(node.target, node.iter)
        elif isinstance(node, ast.Call) and _callee(node) == "parametrize" and len(node.args) > 1:
            names = node.args[0]
            if isinstance(names, ast.Constant) and isinstance(names.value, str):
                listed = [n.strip() for n in names.value.split(",") if n.strip()]
            elif isinstance(names, (ast.Tuple, ast.List)):
                listed = [str(n.value) for n in names.elts if isinstance(n, ast.Constant)]
            else:
                continue
            for i, name in enumerate(listed):
                found[name].append((node.args[1], None if len(listed) == 1 else i))
    return found


@dataclass
class ItemEdits:
    """Edits to the literal items of lists that joins and templates take names from, one per item."""

    edits: dict[int, tuple[int, str, str]] = field(default_factory=dict)
    clashes: set[int] = field(default_factory=set)

    def add(self, node: ast.expr, new: str, why: str, starts: list[int]) -> None:
        """Replace one item's literal; a second, different text for it is a clash."""
        start, end = _span(node, starts)
        old = self.edits.get(start)
        if old is not None and old[1] != new:
            self.clashes.add(start)
        self.edits[start] = (end, new, why)


def _template(node: ast.expr) -> tuple[str, str, str] | None:
    """For ``name`` or ``f"{name}.py"``: the variable and the text before and after it."""
    if isinstance(node, ast.Name):
        return node.id, "", ""
    if not isinstance(node, ast.JoinedStr):
        return None
    values = node.values
    pre = post = ""
    if values and isinstance(values[0], ast.Constant):
        pre, values = str(values[0].value), values[1:]
    if values and isinstance(values[-1], ast.Constant):
        post, values = str(values[-1].value), values[:-1]
    if len(values) != 1 or not isinstance(values[0], ast.FormattedValue):
        return None
    value = values[0]
    if not isinstance(value.value, ast.Name) or value.format_spec is not None or value.conversion != -1:
        return None
    return value.value.id, pre, post


def _strings_of(items: list[ast.expr]) -> list[ast.Constant] | None:
    if not items or not all(isinstance(i, ast.Constant) and isinstance(i.value, str) for i in items):
        return None
    return items  # type: ignore[return-value]


def listed_paths(
    var: str, pre: str, post: str, old_prefix: str, new_prefix: str, found: dict, assigned: dict, plan: Plan
) -> list[tuple[ast.Constant, str]] | None:
    """For a join ``base / <old_prefix> / f"{pre}{var}{post}"``: each listed item and its new text.

    Only a list whose every item names a file or folder under the old prefix
    is taken; None when no such list is found, or an item lands outside the
    new prefix.
    """
    for iterable, index in found.get(var, []):
        items = _strings_of(_elements(iterable, assigned, index))
        if items is None:
            continue
        olds = ["/".join(p for p in (old_prefix, f"{pre}{i.value}{post}") if p) for i in items]
        news = [_mapped_rel(o, plan) for o in olds]
        if not all(
            o in plan.files
            or o in plan.folders
            or o + ".py" in plan.files
            or any(f.startswith(o + "/") for f in plan.files)
            for o in olds
        ):
            continue
        if any(n is None for n in news):
            return None
        out = []
        for item, new in zip(items, news, strict=True):
            if new is None:
                return None
            if new_prefix and not new.startswith(new_prefix + "/"):
                return None
            rest = new[len(new_prefix) + 1 :] if new_prefix else new
            if not (rest.startswith(pre) and rest.endswith(post)):
                return None
            out.append((item, rest[len(pre) : len(rest) - len(post) if post else None]))
        return out
    return []


def listed_names(
    var: str, head: str, post: str, found: dict, assigned: dict, plan: Plan
) -> tuple[str, list[tuple[ast.Constant, str]]] | None:
    """For a template ``f"dev_org.<head>.{var}<post>"``: the new head and each listed item's new text."""
    for iterable, index in found.get(var, []):
        items = _strings_of(_elements(iterable, assigned, index))
        if items is None:
            continue
        olds = [".".join(p for p in (head, f"{i.value}{post}") if p) for i in items]
        if not all(
            o.split(".")[0] in {m.split(".")[0] for m in plan.old_modules}
            and _is_module(f"{PACKAGE}.{o}", plan)
            for o in olds
        ):
            continue
        news = [map_dotted(f"{PACKAGE}.{o}", plan).removeprefix(PACKAGE + ".") for o in olds]
        new_head = map_dotted(f"{PACKAGE}.{head}", plan).removeprefix(PACKAGE + ".") if head else ""
        if not all(n.startswith(new_head + ".") for n in news if new_head):
            new_head = ""
        out = []
        for item, new in zip(items, news, strict=True):
            rest = new[len(new_head) + 1 :] if new_head else new
            if post and not rest.endswith(post):
                return None
            out.append((item, rest[: len(rest) - len(post)] if post else rest))
        return new_head, out
    return None


#: The names a test gives what the quality measure keys by module: a one-word key there is a module name.
MEASURED = frozenset({"members", "modules", "mods", "graph", "upward", "by_module", "measured"})


def _container(node: ast.expr) -> str:
    """The last name of what an expression looks up in: ``CLEAN.members`` gives ``members``."""
    while isinstance(node, (ast.Subscript, ast.Call)):
        node = node.value if isinstance(node, ast.Subscript) else node.func
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def one_word_names(
    tree: ast.Module, starts: list[int], plan: Plan, summary: Summary, fake: list[tuple[int, int]]
) -> tuple[list[tuple[int, int, str]], list[tuple[int, int]]]:
    """In a test, a one-word measured module name, as ``"tui"``, where it is looked up or compared.

    The quality measure names a module by its dotted path below the package,
    so ``modules["tui"]`` becomes ``modules["entries.tui"]``. Only a word the
    table renames counts, and only as a key looked up in, or tested against,
    a map the test names as the measure's, or in a module-level list named
    for modules whose every item is such a name.
    """
    renamed = {old: new for old, new in plan.table.items() if "." not in old and new != old}
    chosen: dict[int, ast.Constant] = {}

    def take(node: ast.AST) -> None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in renamed:
            chosen[id(node)] = node

    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript) and _container(node.value) in MEASURED:
            take(node.slice)
        elif isinstance(node, ast.Compare) and any(_container(c) in MEASURED for c in node.comparators):
            take(node.left)
    for node in tree.body:
        target = node.targets[0] if isinstance(node, ast.Assign) else getattr(node, "target", None)
        value = getattr(node, "value", None)
        named = isinstance(target, ast.Name) and re.search(r"MODULE|NAMED|MEMBER", target.id)
        if named and isinstance(value, (ast.Tuple, ast.List, ast.Set)) and value.elts:
            words = [e for e in value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            if len(words) == len(value.elts) and all(w.value in plan.table for w in words):
                for word in words:
                    take(word)
    edits, spans = [], []
    for node in chosen.values():
        start, end = _span(node, starts)
        if any(a <= start < b for a, b in fake):
            continue
        spans.append((start, end))
        edits.append((start, end, f'"{renamed[str(node.value)]}"'))
        summary.counts["one-word names in tests"] += 1
    return edits, spans


def dotted_templates(
    tree: ast.Module,
    source: str,
    starts: list[int],
    plan: Plan,
    summary: Summary,
    items: ItemEdits,
    rel: str,
    fake: list[tuple[int, int]],
) -> tuple[list[tuple[int, int, str]], list[tuple[int, int]]]:
    """Edits for ``f"dev_org.core.{name}"`` built over a listed name, through the rename table."""
    found, assigned = bindings(tree), _assigned(tree)
    edits, spans = [], []
    for node in ast.walk(tree):
        if not isinstance(node, ast.JoinedStr) or not node.values:
            continue
        first = node.values[0]
        if not (isinstance(first, ast.Constant) and str(first.value).startswith(PACKAGE + ".")):
            continue
        if any(a <= _span(node, starts)[0] < b for a, b in fake):
            continue
        pre = str(first.value)
        head = pre[len(PACKAGE) + 1 :].rstrip(".")
        shape = _template(node)
        split = head and map_dotted(f"{PACKAGE}.{head}", plan) == f"{PACKAGE}.{head}"
        result = None
        if shape is not None and pre.endswith(".") and re.fullmatch(r"[\w.]+", pre):
            var, _, post = shape
            result = listed_names(var, head, post, found, assigned, plan)
        if result is None:
            if split and head.split(".")[0] in {n.split(".")[0] for n in plan.names}:
                line = node.lineno
                summary.unresolved[
                    f'{rel}:{line}: a name built as f"{pre}{{...}}" has no listed names to rename'
                ] += 1
            continue
        start, end = _span(node, starts)
        spans.append((start, end))
        new_head, listed = result
        if new_head != head:
            quote = source[start + 1] if source[start] in "fF" else '"'
            text = f"f{quote}{PACKAGE}.{new_head + '.' if new_head else ''}{{{var}}}{post}{quote}"  # type: ignore[possibly-undefined]
            edits.append((start, end, text))
        for item, new in listed:
            if new != item.value:
                items.add(item, f'"{new}"', "name", starts)
        summary.counts["names built from a list"] += 1
    return edits, spans


#: The width the specification pages keep to; a page whose lines all fit it keeps fitting it.
PAGE_WIDTH = 80


def wrap_markdown(old: str, new: str, summary: Summary) -> str:
    """Break a prose line the rewrite pushed past 80 columns, in a page whose lines all fitted before."""
    if any(len(line) > PAGE_WIDTH for line in old.splitlines()):
        return new
    out, fenced = [], False
    for whole in new.split("\n"):
        line = whole
        if line.lstrip().startswith("```"):
            fenced = not fenced
        if fenced or len(line) <= PAGE_WIDTH or line.lstrip().startswith(("|", "#")):
            out.append(line)
            continue
        lead = re.match(r"\s*(?:[-*] |\d+\. |> )?", line)
        indent = (
            " " * len(lead.group(0))
            if lead and not line.lstrip().startswith(">")
            else (lead.group(0) if lead else "")
        )
        while len(line) > PAGE_WIDTH:
            cut = line.rfind(" ", len(indent) + 1, PAGE_WIDTH + 1)
            if cut <= len(indent):
                break
            out.append(line[:cut])
            line = indent + line[cut + 1 :]
        out.append(line)
        summary.counts["long page lines wrapped"] += 1
    return "\n".join(out)


def _split_summary(line: str) -> list[str] | None:
    """A one-line docstring grown too long, cut at its first colon into a summary and a paragraph."""
    match = re.fullmatch(r'(\s*)(r?""")(.+?): (.+)"""', line)
    if match is None:
        return None
    indent, quote, head, rest = match.groups()
    rest = rest[:1].upper() + rest[1:]
    if len(indent) + len(quote) + len(head) + 1 > LINE_LIMIT or len(indent) + len(rest) > LINE_LIMIT:
        return None
    return [f"{indent}{quote}{head}.", "", f"{indent}{rest}", f'{indent}"""']


#: ``from dev_org.core import x`` names the module ``dev_org.core.x``; after the move the
#: package is the module's own folder, so a test asks which imported names are modules.
_SUBMODULES = '''

def _submodules(node: ast.ImportFrom) -> list[str]:
    """The modules a ``from package import x`` names, wherever the layer folders nest them (ADR-DEV-047)."""
    found = []
    for alias in node.names:
        name = f"{node.module}.{alias.name}"
        try:
            spec = importlib.util.find_spec(name)
        except ModuleNotFoundError:
            spec = None
        if spec is not None:
            found.append(name)
    return found
'''
_BUILDER_SHAPES = (
    # The helper that lists the imported module and, for the core, each name after it.
    re.compile(
        r"(?P<i>[ ]+)(?P<v>\w+)\.append\(node\.module\)\n(?P=i)if node\.module == \"dev_org\.core\":\n"
        r"(?P=i)    (?P=v)\.extend\(f\"dev_org\.core\.\{alias\.name\}\" for alias in node\.names\)\n"
    ),
    # The helper that returns the core's module for a name, or the module the import names.
    re.compile(
        r"(?P<i>[ ]+)if node\.module == \"dev_org\.core\":\n"
        r"(?P=i)    return \[f\"dev_org\.core\.\{alias\.name\}\" for alias in node\.names\]\n"
        r"(?P=i)return \[node\.module\]\n"
    ),
    # The helper that gathers the core's modules into a set, in a branch of its own.
    re.compile(
        r"(?P<i>[ ]+)elif isinstance\(node, ast\.ImportFrom\) and node\.module == \"dev_org\.core\":\n"
        r"(?P=i)    (?P<v>\w+) \|= \{f\"dev_org\.core\.\{alias\.name\}\" for alias in node\.names\}\n"
    ),
)


def top_folder_tests(text: str, plan: Plan, summary: Summary) -> str:
    """``path.parts[0] == "providers"`` for a top folder that moved down: compare its new parts instead."""

    def part(match: re.Match[str]) -> str:
        new = plan.folders.get(match.group(3))
        if new is None or "/" not in new:
            return match.group(0)
        parts = new.split("/")
        summary.counts["top-folder tests"] += 1
        spelled = ", ".join(f'"{p}"' for p in parts)
        return f"{match.group(1)}.parts[:{len(parts)}] {match.group(2)} ({spelled})"

    return re.sub(r"(\.relative_to\([\w.]+\))\.parts\[0\] (==|!=) \"(\w+)\"", part, text)


def package_builders(text: str, summary: Summary, rel: str) -> str:
    """A test helper that spells ``dev_org.core.<x>`` for ``from dev_org.core import x``, asking instead.

    The core's modules now sit in domain folders, so ``from dev_org.core.board.issues
    import show_door`` names ``dev_org.core.board.issues.show_door``; the helper
    asks which of the imported names are modules rather than assume the flat core.
    """
    if 'node.module == "dev_org.core"' not in text:
        return text
    replacements = (
        lambda m: f"{m['i']}{m['v']}.extend(_submodules(node) or [node.module])\n",
        lambda m: f"{m['i']}return _submodules(node) or [node.module]\n",
        lambda m: (
            f"{m['i']}elif isinstance(node, ast.ImportFrom) and _submodules(node):\n"
            f"{m['i']}    {m['v']} |= set(_submodules(node))\n"
        ),
    )
    new = text
    for shape, replacement in zip(_BUILDER_SHAPES, replacements, strict=True):
        new = shape.sub(replacement, new)
    if new == text:
        summary.unresolved[
            f"{rel}: a helper compares node.module with dev_org.core in a shape not known"
        ] += 1
        return text
    first_def = re.search(r"^(?:def|class|@)", new, re.MULTILINE)
    cut = first_def.start() if first_def else len(new)
    new = new[:cut].rstrip("\n") + "\n\n" + _SUBMODULES.lstrip("\n") + "\n\n" + new[cut:]
    if "import importlib.util" not in new:
        new = new.replace("import ast\n", "import ast\nimport importlib.util\n", 1)
    summary.counts["import helpers that ask for modules"] += 1
    for key in [k for k in summary.unresolved if k.startswith(f"{rel}:") and "a name built as" in k]:
        del summary.unresolved[key]
    return new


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


#: Domain folders whose code reaches names its providers do not offer: the move gives them no
#: uses, so the import check stays off there as it was before the move.
UNCHECKED = frozenset({"service/delivery", "service/hosts", "service/board", "service/journal"})
#: Why a sideways pair from such a folder is allowed.
UNLISTED_REASON = "in the domain order; the folder lists no uses yet, so its import check stays off"
#: The patches that fix what no rule of the script can, one per cause, applied after the rewrite.
FIXUPS = Path("scripts") / "folder_move_fixups"


def apply_fixups(summary: Summary) -> bool:
    """Apply every recorded fixup patch in name order; False, and nothing more, when one does not apply."""
    if not FIXUPS.is_dir():
        return True
    tracked = git("ls-files").splitlines()
    for patch in sorted(FIXUPS.glob("*.patch")):
        text = _follow_moved_files(patch.read_text(encoding="utf-8"), tracked)
        for part in re.split(r"(?m)^(?=diff --git )", text):
            if not part.strip():
                continue
            error = _apply(part)
            if error and _apply(part, "--reverse", "--check"):
                print(f"the fixup {patch.name} does not apply: {error[:400]}", file=sys.stderr)
                return False
            if error:
                # The rewrite already made this file's change, as a rule the move learnt later does.
                summary.counts["fixup files the rewrite already made"] += 1
        summary.counts["fixups applied"] += 1
    return True


def _apply(patch: str, *flags: str) -> str:
    """Apply one file's patch to the index and the tree; git's error, or empty when it applied."""
    command = ["git", "apply", *(flags or ("--index",)), "-"]
    done = subprocess.run(command, input=patch, capture_output=True, text=True, check=False)
    return done.stderr.strip() or "git apply failed" if done.returncode else ""


def _follow_moved_files(text: str, tracked: list[str]) -> str:
    """The patch with each file main has moved since it was written pointed at the file's new place.

    Main keeps moving test files into their module's folder while the move
    waits, so a patch may name a path that is gone. A file is followed only
    when exactly one tracked file has its name; otherwise the patch is left
    to fail, and the run stops.
    """
    present = set(tracked)
    by_name: dict[str, list[str]] = {}
    for path in tracked:
        by_name.setdefault(Path(path).name, []).append(path)
    for old in sorted(set(re.findall(r"^diff --git a/(\S+) b/\S+$", text, flags=re.MULTILINE))):
        places = by_name.get(Path(old).name, [])
        if old in present or len(places) != 1:
            continue
        new = places[0]
        text = re.sub(rf"(diff --git a/| b/|--- a/|\+\+\+ b/){re.escape(old)}(?=\s)", rf"\g<1>{new}", text)
    return text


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
            if f"{layer}/{domain}" in UNCHECKED:
                siblings = {f"{PACKAGE}.{layer}.{other}": other for other in domains}
                summary.unlisted |= {
                    f"{layer}/{domain} -> {layer}/{siblings[u]}" for u in uses if u in siblings
                }
            lines = [
                f"# {domains[domain]}",
                "# A domain folder of ADR-DEV-047. It may import a sibling domain of its layer only",
                "# when it is listed under uses, and the siblings listed sit earlier in the layer's",
                "# domain order; the lower layers it reads are listed as well.",
                "",
                "[module]",
                f'name = "{own}"',
                f'purpose = "{domains[domain]}"',
            ]
            if f"{layer}/{domain}" in UNCHECKED:
                # Listing uses turns on the full import check, which these folders' code never had.
                lines += [
                    "# No uses yet: listing them turns on the full import check, which this code",
                    "# did not have before the move and does not pass; an issue turns it on.",
                ]
            else:
                lines += ["uses = [", *[f'    "{u}",' for u in sorted(uses)], "]"]
            lines += [
                "",
                "# Who looks after the domain folder: read by dev-org who and the delivery brief.",
                "[maintainers]",
                'module_expert = "AGENTS.md"',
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
        summary.upward.add(f"{path.relative_to(SRC)}: {target}")
        return None
    domain = (
        parts[1] if len(parts) > 1 and (SRC / parts[0] / parts[1]).is_dir() and parts[1] != "tests" else None
    )
    if domain is None:
        return ".".join([PACKAGE, *parts[:2]])
    name = f"{PACKAGE}.{parts[0]}.{domain}"
    if other_rank == rank and domain in order and order.index(domain) > index:
        summary.against[f"{layer}/{order[index]} -> {layer}/{domain}"] += 1
        return None
    return name


GUARD = Path("tests") / "_layer_folders.py"


def write_exceptions(summary: Summary) -> bool:
    """Name each import against the domain order, and each upward one, as a known exception of the guard.

    ADR-DEV-047 cuts these edges after the move, not in it; until then the
    folder-import guard lists each with its reason, and the lists may only
    shrink.
    """
    if not GUARD.is_file() or not (summary.against or summary.upward or summary.unlisted):
        return False
    text = GUARD.read_text()
    reason = "imports against the domain order, kept by the move; cut after it (ADR-DEV-047)"
    sideways = "".join(
        f'    "{pair}":\n        "{count} import{"s" if count > 1 else ""} {reason}",\n'
        for pair, count in sorted(summary.against.items())
    ) + "".join(f'    "{pair}":\n        "{UNLISTED_REASON}",\n' for pair in sorted(summary.unlisted))
    upward = "".join(
        f'    "{line}":\n        "imports a higher layer, kept by the move; cut after it (ADR-DEV-047)",\n'
        for line in sorted(summary.upward)
    )
    done = False
    for name, body in (("SIDEWAYS_ALLOWED", sideways), ("UPWARD_ALLOWED", upward)):
        empty = f"{name}: dict[str, str] = {{}}\n"
        if body and empty in text:
            text = text.replace(empty, f"{name}: dict[str, str] = {{\n{body}}}\n", 1)
            summary.counts["known exceptions written into the guard"] += body.count("\n") // 2
            done = True
        elif body:
            summary.unresolved[f"{GUARD}: no empty {name} to write the known exceptions into"] += 1
    GUARD.write_text(text)
    return done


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
            path.suffix not in TEXT_SUFFIXES and ".githooks" not in path.parts and path.name not in TEXT_NAMES
        ):
            continue
        try:
            old = path.read_text()
        except UnicodeDecodeError:
            continue
        is_profile = path.name == "profile.py" and "_CLEAN_MEMBERS" in old
        # A test that finds the repository through __file__ names no module, but its parents change too.
        if "dev_org" not in old and "__file__" not in old and not is_profile:
            continue
        new = rewrite_content(rel, old, plan, summary)
        if new != old:
            path.write_text(new)
            changed.append(rel)
    summary.files_changed.update(changed)
    return changed


def rewrite_content(rel: str, old: str, plan: Plan, summary: Summary) -> str:
    """The text of the file at ``rel``, in the old layout, with every moved name and path rewritten."""
    path = Path(rel)
    if rel.startswith(RECORDS):
        return record_paths(old, plan, summary)
    if path.suffix == ".py":
        new = rewrite_python(old, plan, summary, rel)
        new = package_builders(new, summary, rel) if "tests" in path.parts else new
        new = top_folder_tests(new, plan, summary)
        new = (
            rewrite_profile(new, plan, summary)
            if path.name == "profile.py" and "_CLEAN_MEMBERS" in old
            else new
        )
        return wrap_long_lines(old, new, summary)
    config = path.suffix in {".toml", ".json", ".yml", ".yaml"} or path.name in TEXT_NAMES
    new = rewrite_pyproject(old, plan, summary) if rel == "pyproject.toml" else old
    new = rewrite_text(new, plan, summary, kind="config" if config else "text")
    if path.suffix == ".md":
        new = wrap_markdown(old, relative_links(new, plan, summary, rel), summary)
    return new


def record_paths(text: str, plan: Plan, summary: Summary) -> str:
    """In a decision record, each ``src/dev_org/...`` path to a Python file that moved, at its new place."""

    def path(match: re.Match[str]) -> str:
        found = match.group(0)
        rel = found.removeprefix(f"{SRC}/")
        new = plan.files.get(rel)
        if not found.endswith(".py") or new is None or new == rel:
            return found
        summary.counts["paths in decision records"] += 1
        return f"{SRC}/{new}"

    return re.sub(r"(?<![\w/.])src/dev_org(?:/[\w.\-]+)+\.py(?![\w/])", path, text)


def guide_listings(plan: Plan, summary: Summary) -> list[str]:
    """In a guide that lists its folder's files, a line for each Python file the move brought into the folder.

    A guide's "What is here" section names each file as ``- `name`:``, and its
    test refuses a file the list leaves out; a package moved into the folder
    brings files the guide never listed.
    """
    changed = []
    for guide in sorted(SRC.rglob("AGENTS.md")):
        rel = str(guide.relative_to(SRC))
        text = guide.read_text()
        section = re.search(r"^## What is here\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
        if section is None or not re.search(r"^- `[^`]+`:", section.group(1), re.MULTILINE):
            continue
        folder = guide.parent
        old_folder = str(Path(plan.reverse.get(rel, rel)).parent)
        listed = set(re.findall(r"^- `([^`]+)`:", section.group(1), re.MULTILINE))
        added = []
        for path in sorted(folder.rglob("*.py")):
            inner = path.relative_to(folder)
            if "tests" in inner.parts or inner.as_posix() in listed:
                continue
            old = plan.reverse.get(str(path.relative_to(SRC)), "")
            if old.startswith(old_folder + "/"):
                continue  # it was here before the move; the guide's own gap is not the move's
            added.append(f"- `{inner.as_posix()}`: moved here from `{old}` by ADR-DEV-047.\n")
        if added:
            body = section.group(1).rstrip("\n") + "\n" + "".join(added) + "\n"
            guide.write_text(text[: section.start(1)] + body + text[section.end(1) :])
            summary.counts["files listed in guides"] += len(added)
            changed.append(str(guide))
    return changed


#: Where the folder-size guard keeps its allow-list: the quality folder since issue #6593, the test before.
SIZES_PLACES = (
    Path("src/dev_org/core/observe/quality/quality/folder_size.py"),
    Path("tests") / "test_folder_size.py",
)


def folder_allowances(summary: Summary) -> Path | None:
    """Set the folder-size guard's allow-list to the folders the move leaves above 30 entries, at their count.

    The guard lets a long folder stay only at the count it had; the move
    changes every folder, so the list is measured again, the way the guard
    counts: no cache, hidden, test or snapshot folder.
    """
    places = [p for p in SIZES_PLACES if p.is_file() and "ALLOWED: dict[str, int]" in p.read_text()]
    if not places:
        return None
    sizes_file = places[0]
    text = sizes_file.read_text()
    match = re.search(r"^ALLOWED: dict\[str, int\] = \{\n.*?^\}\n", text, re.MULTILINE | re.DOTALL)
    if match is None:
        summary.unresolved[f"{sizes_file}: no ALLOWED list to measure again"] += 1
        return None
    sizes = {}
    for folder in [SRC, *(p for p in SRC.rglob("*") if p.is_dir())]:
        name = folder.relative_to(SRC.parent)
        if any(part.startswith(".") or part in {"__pycache__", "tests", "snapshots"} for part in name.parts):
            continue
        count = sum(1 for e in folder.iterdir() if not (e.name.startswith(".") or e.name == "__pycache__"))
        if count > 30:  # noqa: PLR2004 - the guard's own limit
            sizes[name.as_posix()] = count
    body = "".join(f'    "{name}": {count},\n' for name, count in sorted(sizes.items()))
    lines = (
        "ALLOWED: dict[str, int] = {\n    # Measured again after the scripted move of ADR-DEV-047.\n"
        + body
        + "}\n"
    )
    sizes_file.write_text(text[: match.start()] + lines + text[match.end() :])
    summary.counts["long folders allowed at their new count"] += len(sizes)
    return sizes_file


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
    long_lines = ["check", "--select", "E501", "--force-exclude", "--output-format", "concise"]
    done = subprocess.run(
        ["uv", "run", "--quiet", "ruff", *long_lines, *python_files],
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
    for pair, count in sorted(summary.against.items()):
        print(f"known exception, against the domain order: {pair} ({count} imports)")
    for line in sorted(summary.upward):
        print(f"known exception, upward: {line}")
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
    module_anchors(plan)
    inits = add_inits(summary)
    changed = rewrite(plan, summary)
    domain_tomls = add_domain_modules(summary)
    if write_exceptions(summary):
        changed.append(str(GUARD))
    sizes_file = folder_allowances(summary)
    if sizes_file is not None:
        changed.append(str(sizes_file))
    changed += guide_listings(plan, summary)
    python = sorted({*(c for c in changed if c.endswith(".py")), *(str(p) for p in inits)})
    tidy(python, summary)
    git("add", "-A")
    if not apply_fixups(summary):
        report(summary)
        return 1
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
