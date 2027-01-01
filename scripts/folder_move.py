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
    "entries": "What a person or another program starts: the command line, the terminal view, voice and the API.",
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
TEXT_SUFFIXES = {".py", ".md", ".toml", ".json", ".yml", ".yaml", ".txt", ".sh", ".cfg", ".ini", ".rst", ".html"}

DOTTED = re.compile(r"(?<![\w.])dev_org(?:\.[A-Za-z_]\w*)+")
PATH = re.compile(r"(?<![\w/.])src/dev_org(?:/[\w.\-]+)*/?")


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
    done = subprocess.run(["git", *args], capture_output=capture, text=True, check=True)  # noqa: S603, S607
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
        if owner_of(rel, table) is None and not any(rel == s or rel.startswith(s + "/") for s in STAYS):
            if not any(rel.startswith(d + "/") for d in DATA_FOLDERS):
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
    moves += [(old, new) for old, new in DATA_FOLDERS.items()]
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
    return Plan(table, moves, names, files, folders, old_modules)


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
    rel = core.removeprefix(str(SRC)).strip("/")
    if not rel:
        return text
    new = _mapped_rel(rel, plan)
    if new is None:
        new = _scattered(rel, plan)
        if new != rel:
            summary.unresolved[f"path {core} (its files scatter; written as {SRC}/{new})"] += 1
    return f"{SRC}/{new}" + ("/" if slash else "") + trail


def _mapped_rel(rel: str, plan: Plan) -> str | None:
    """The new place of one path relative to src/dev_org, or None when its contents scatter."""
    if rel in plan.files:
        return plan.files[rel]
    if rel + ".py" in plan.files:
        moved = plan.files[rel + ".py"]
        return moved.removesuffix("/__init__.py").removesuffix(".py")
    best = max((old for old in plan.folders if rel == old or rel.startswith(old + "/")), key=len, default=None)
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

    return PATH.sub(path, DOTTED.sub(dotted, text))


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
            old = text[start:end]
            new = rewrite_text(old, plan, summary, kind="string")
            if new != old:
                edits.append((start, end, new))
        i += 1
    for start, end, new in sorted(edits, reverse=True):
        text = text[:start] + new + text[end:]
    return text


def _after_dot(tokens: list[tokenize.TokenInfo], i: int) -> bool:
    return i > 0 and tokens[i - 1].string == "."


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
            _members_edits(value, table, replace_const, edits, starts, summary)
        if name == "_CLEAN_SUBLEVELS":
            for const in ast.walk(value):  # type: ignore[arg-type]
                if isinstance(const, ast.Constant) and isinstance(const.value, str) and const.value in table:
                    replace_const(const, table[const.value])
    for start, end, new in sorted(edits, reverse=True):
        text = text[:start] + new + text[end:]
    return text.replace('entries: tuple[str, ...] = ("cli.py", "voice/plugin.py")',
                        'entries: tuple[str, ...] = ("cli.py", "entries/voice/plugin.py")')


def _members_edits(value: ast.BinOp, table: dict[str, str], replace_const, edits, starts, summary) -> None:  # noqa: ANN001
    """The member map's literal keys and its generated ``core.<name>`` keys, renamed."""
    literal, generated = value.left, value.right
    listed = set()
    if isinstance(literal, ast.Dict):
        listed = {k.value for k in literal.keys if isinstance(k, ast.Constant)}
        for key in literal.keys:
            if not isinstance(key, ast.Constant):
                continue
            if key.value in table:
                if table[key.value] != key.value:
                    replace_const(key, table[key.value])
            else:
                children = [new for old, new in table.items() if old.startswith(key.value + ".") and old not in listed]
                tops = {new.split(".")[0] for new in children}
                if len(tops) == 1 and tops != {key.value}:
                    replace_const(key, tops.pop())
    if isinstance(generated, ast.DictComp):
        key = generated.key
        start = starts[key.lineno - 1] + key.col_offset
        end = starts[key.end_lineno - 1] + key.end_col_offset
        edits.append((start, end, "name"))
        for const in ast.walk(generated.generators[0].iter):
            if isinstance(const, ast.Constant) and isinstance(const.value, str) and f"core.{const.value}" in table:
                replace_const(const, table[f"core.{const.value}"])


def rewrite_pyproject(text: str, plan: Plan, summary: Summary) -> str:
    """The per-file settings of a folder whose files scatter, and the mypy exclusion, pointed at the new folders."""
    lines = []
    for line in text.splitlines(keepends=True):
        match = re.match(r'^"src/dev_org/([\w/]+)/\*" = (.*)$', line.rstrip("\n"))
        if match and _mapped_rel(match.group(1), plan) is None:
            folder = match.group(1)
            parents = {str(Path(new).parent) for old, new in plan.files.items() if str(Path(old).parent) == folder}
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
    if len(parts) == 2 and parts[1] in DOMAINS.get(parts[0], {}):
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
    summary.counts["domain module.toml files added"] += len(made)
    return made


def _use_of(target: str, own: str, layer: str, rank: int, order: list[str], index: int, summary: Summary, path: Path) -> str | None:  # noqa: PLR0913, E501
    if target == own or target.startswith(own + "."):
        return None
    parts = target.split(".")[1:]
    if not parts or parts[0] not in LAYERS:
        return f"{PACKAGE}.{parts[0]}" if parts else None
    other_rank = list(LAYERS).index(parts[0])
    if other_rank > rank:
        summary.unresolved[f"upward import {path.relative_to(SRC)} -> {target}"] += 1
        return None
    domain = parts[1] if len(parts) > 1 and (SRC / parts[0] / parts[1]).is_dir() and parts[1] != "tests" else None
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
        if path.name == "renames.toml" or (path.suffix not in TEXT_SUFFIXES and ".githooks" not in path.parts):
            continue
        try:
            old = path.read_text()
        except UnicodeDecodeError:
            continue
        if "dev_org" not in old:
            continue
        if path.suffix == ".py":
            new = rewrite_python(old, plan, summary, rel)
            if path.name == "profile.py" and "_CLEAN_MEMBERS" in new:
                new = rewrite_profile(new, plan, summary)
        else:
            kind = "config" if path.suffix in {".toml", ".json", ".yml", ".yaml"} else "text"
            new = rewrite_text(old, plan, summary, kind=kind)
            if rel == "pyproject.toml":
                new = rewrite_pyproject(new, plan, summary)
        if new != old:
            path.write_text(new)
            changed.append(rel)
    summary.files_changed.update(changed)
    return changed


def tidy(python_files: list[str], summary: Summary) -> None:
    """Sort the imports and format the Python files the rewrite touched, as the checks want them."""
    if not python_files:
        return
    for args in (["check", "--select", "I", "--fix", "--quiet"], ["format", "--quiet"]):
        done = subprocess.run(["uv", "run", "--quiet", "ruff", *args, *python_files], capture_output=True, text=True, check=False)  # noqa: S603, S607, E501
        if done.returncode not in (0, 1):
            summary.notes.append(f"ruff {args[0]} failed: {done.stderr.strip()[:200]}")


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
