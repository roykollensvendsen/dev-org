"""Which tests a change reaches through the imports the code really makes (issue #5758).

The module rule of ADR-DEV-036 gives up when a changed file belongs to no
declared module, or a module names no tests. This rule reads the imports
instead: a test runs when it imports a changed Python file, directly or
through other files. A test that imports nothing from the source tree always
runs, because the imports cannot tell what it reads. The whole suite runs
when a changed file is not Python, lies outside the source and test folders,
is gone, or is a `conftest.py`, `pyproject.toml` or `uv.lock`.

CI loads the module rule by its path before the project is installed, and
that rule loads this file the same way, so it imports the standard library
alone.
"""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

#: Folders whose Python files the rule reads, relative to the checkout.
FOLDERS = ("src", "tests")
#: Files whose change can affect every test, so they take the whole suite.
EVERYWHERE = ("pyproject.toml", "uv.lock", "conftest.py")

#: Above this share of the test files, the whole suite runs instead. It runs
#: split over parallel groups, while the chosen tests run in one job: on
#: 29.12 a choice of nearly every test took 17 minutes there, against about
#: 6 for the groups, and a timed test failed for it (issue #5819).
WHOLE_SHARE = 0.5

#: Below this many test files one job is quick whatever it chooses, so the
#: share above is not applied.
WHOLE_FLOOR = 40


def _dotted(path: str) -> str:
    """The name a file is imported by: below `src/`, or from the checkout's top."""
    parts = path.removesuffix(".py").split("/")
    if parts[0] == "src":
        parts = parts[1:]
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _is_test(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return name.startswith("test_") and name.endswith(".py")


def _named(node: ast.AST, package: str) -> list[str]:
    """The dotted names one import statement can load, each with its parents."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if not isinstance(node, ast.ImportFrom):
        return []
    base = node.module or ""
    if node.level:
        anchor = package.split(".")[: len(package.split(".")) - node.level + 1]
        base = ".".join([*anchor, *([base] if base else [])])
    return [base, *(f"{base}.{alias.name}" for alias in node.names)]


def _statements(source: str) -> Iterator[ast.AST]:
    """The import statements of a file, read line by line instead of parsing the whole file.

    Parsing every file takes far longer than reading its import lines. A
    line that only looks like an import, as in a docstring, is skipped when
    it does not parse, or adds a harmless extra user when it does.
    """
    lines = iter(source.splitlines())
    for line in lines:
        text = line.strip()
        if not text.startswith(("import ", "from ")):
            continue
        while text.count("(") > text.count(")"):
            text += next(lines, ")")
        try:
            yield from ast.parse(text).body
        except SyntaxError:
            continue


def _imports(path: str, source: str) -> set[str]:
    """Every dotted name a file's imports can load, with each parent package they run."""
    package = _dotted(path).rpartition(".")[0] if not path.endswith("__init__.py") else _dotted(path)
    names: set[str] = set()
    for node in _statements(source):
        for name in _named(node, package):
            parts = name.split(".")
            names |= {".".join(parts[:end]) for end in range(1, len(parts) + 1)}
    return names


def _sources(root: Path) -> dict[str, str]:
    """Every Python file in the rule's folders, by its path relative to ``root``."""
    files = {}
    for folder in FOLDERS:
        for file in (root / folder).rglob("*.py"):
            files[file.relative_to(root).as_posix()] = file.read_text(encoding="utf-8")
    return files


def _users(files: dict[str, str]) -> dict[str, set[str]]:
    """For each file, the files that import it; a bare name also finds a file beside the importer."""
    by_name = {_dotted(path): path for path in files}
    users: dict[str, set[str]] = {path: set() for path in files}
    for path, source in files.items():
        folder = _dotted(path).rpartition(".")[0]
        for name in _imports(path, source):
            for known in (name, f"{folder}.{name}" if folder else name):
                if known in by_name and by_name[known] != path:
                    users[by_name[known]].add(path)
    return users


def _reached(start: Iterable[str], users: dict[str, set[str]]) -> set[str]:
    """The files given and every file that imports one of them, directly or through others."""
    reached = set(start)
    waiting = list(reached)
    while waiting:
        found = users.get(waiting.pop(), set()) - reached
        reached |= found
        waiting.extend(found)
    return reached


def _needs_whole(paths: list[str], files: dict[str, str]) -> bool:
    """Whether a change of these files can reach tests the imports cannot name."""
    return not paths or any(path.rsplit("/", 1)[-1] in EVERYWHERE or path not in files for path in paths)


def importing_tests(paths: Iterable[str], root: Path) -> tuple[str, ...]:
    """The test files that import one of these files, directly or through others (issue #5781).

    Unlike :func:`reached_tests` it never asks for the whole suite: a file the
    rule does not read is skipped, and a test that imports nothing is left out.
    """
    files = _sources(root)
    known = [path for path in paths if path in files]
    return tuple(sorted(path for path in _reached(known, _users(files)) if _is_test(path)))


def direct_tests(paths: Iterable[str], root: Path) -> tuple[str, ...]:
    """The test files that import one of these files themselves, not through others."""
    files = _sources(root)
    users = _users(files)
    return tuple(sorted(user for path in paths for user in users.get(path, ()) if _is_test(user)))


def direct_importers(paths: Iterable[str], root: Path) -> tuple[str, ...]:
    """The source files that import one of these files themselves, not through others (issue #5864)."""
    users = _users(_sources(root))
    return tuple(sorted({user for path in paths for user in users.get(path, ()) if user.startswith("src/")}))


def reached_tests(paths: Iterable[str], root: Path) -> tuple[str, ...]:
    """The test files a change of these files reaches in the checkout at ``root``; empty for all."""
    changed = [path for path in paths if path]
    files = _sources(root)
    if _needs_whole(changed, files):
        return ()
    users = _users(files)
    source = [path for path in files if path.startswith("src/")]
    free = {path for path in files if _is_test(path)} - _reached(source, users)
    reached = {path for path in _reached(changed, users) if _is_test(path)}
    return _narrow_or_whole(reached | free, files)


def _narrow_or_whole(chosen: set[str], files: dict[str, str]) -> tuple[str, ...]:
    """The chosen tests, or empty for the whole suite where they are most of a large one."""
    every = [path for path in files if _is_test(path)]
    if len(every) >= WHOLE_FLOOR and len(chosen) > WHOLE_SHARE * len(every):
        return ()
    return tuple(sorted(chosen))
