"""How much each module's folder holds of its own (issue #5856, epic #5765).

Epic #5765 moves what a module owns into its folder: its tests, its rules
page, its docs and its agent file. This measure shows how far that has come.
A module is a folder under ``src/`` with a ``module.toml``. Its folder holds
its own tests when a test file lies below its ``tests/`` folder, its rules
when a ``SPEC.md`` lies beside the ``module.toml``, its docs when a file lies
below its ``docs/`` folder, and its agent file when an ``AGENTS.md`` lies beside it.

The share counts every test file (``test_*.py``) in the checkout, the shared
``tests/`` folder included, and says how many lie inside a module's folder.
A test of the test setup itself belongs to no module, so it is left out (issue
#6967): it lies in ``tests/`` and imports only the suite's own helpers there.
Everything is worked out from a list of paths and a way to read one, so main's
tree, read from Git, is measured the same way as the checkout on disk.
"""

from __future__ import annotations

import ast
import sys
import tomllib
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    #: Answers the source of one file, given its path as listed.
    type Read = Callable[[str], str]

#: The quality document's field that holds this part.
FIELD = "module_folders"
#: The file that makes a folder a module.
DECLARATION = "module.toml"
#: The folders searched for modules and for test files, relative to the checkout.
SEARCHED = ("src", "tests")
#: What a module's folder may hold of its own, by the key the document gives each.
OWN = ("tests", "rules", "docs", "agents")
#: The folder of the tests no module owns, where the suite's own helpers lie too.
SHARED = "tests"
#: What any test may import beside the suite's helpers and still test only the setup.
_NEUTRAL = sys.stdlib_module_names | {"pytest", "_pytest", "conftest"}


def _is_test(path: str) -> bool:
    name = PurePosixPath(path).name
    return name.startswith("test_") and name.endswith(".py")


def module_folders(paths: Iterable[str]) -> list[str]:
    """The folder of each module among ``paths``: each ``src/`` folder that holds a ``module.toml``."""
    return sorted(
        str(PurePosixPath(p).parent) for p in paths if p.startswith("src/") and p.endswith(f"/{DECLARATION}")
    )


def _within(path: str, folder: str) -> bool:
    return path.startswith(f"{folder}/")


def holds(folder: str, paths: Sequence[str]) -> dict[str, bool]:
    """Which of its own things the module's ``folder`` holds, by the keys of :data:`OWN`."""
    return {
        "tests": any(_is_test(p) and _within(p, f"{folder}/tests") for p in paths),
        "rules": f"{folder}/SPEC.md" in paths,
        "docs": any(_within(p, f"{folder}/docs") for p in paths),
        "agents": f"{folder}/AGENTS.md" in paths,
    }


def _imported(source: str) -> set[str]:
    """The modules a source imports anywhere, by full name; ``from tests import x`` gives ``tests.x``."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module == SHARED:
            found.update(f"{SHARED}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module or "")
    return found


def _suite_modules(paths: Iterable[str]) -> set[str]:
    """What lies right below the shared folder, by the bare name the tests import it under."""
    return {PurePosixPath(path).parts[1].removesuffix(".py") for path in paths if _within(path, SHARED)}


def _only_setup(source: str, suite: set[str]) -> bool:
    """Whether a test imports a helper of the suite, and nothing but the suite beside the neutral modules."""
    try:
        names = {name.removeprefix(f"{SHARED}.").split(".")[0] for name in _imported(source)}
    except SyntaxError:
        return False
    helpers = {name for name in names & suite if not name.startswith("test_")}
    return bool(helpers) and names <= suite | _NEUTRAL


def setup_tests(paths: Iterable[str], read: Read) -> set[str]:
    """The shared tests of the test setup itself, which belong to no module (issue #6967)."""
    listed = list(paths)
    suite = _suite_modules(listed)
    shared = (path for path in listed if _is_test(path) and _within(path, SHARED))
    return {path for path in shared if _only_setup(read(path), suite)}


def counted_tests(paths: Sequence[str], read: Read | None = None) -> tuple[list[str], list[str]]:
    """The test files the share counts: those in a module's folder, and those outside every one.

    Without ``read`` no file can be told to test the setup, so every test file counts.
    """
    folders = module_folders(paths)
    left_out = set() if read is None else setup_tests(paths, read)
    tests = [path for path in paths if _is_test(path) and path not in left_out]
    inside = [path for path in tests if any(_within(path, folder) for folder in folders)]
    return inside, sorted(set(tests) - set(inside))


def tests_share(paths: Sequence[str], read: Read | None) -> dict[str, Any]:
    """How many test files there are, how many lie in a module's folder, and that share in percent."""
    inside, outside = counted_tests(paths, read)
    total = len(inside) + len(outside)
    share = round(100 * len(inside) / total, 1) if total else None
    return {"test_files": total, "in_module_folders": len(inside), "share": share}


def measure_paths(
    paths: Iterable[str], names: dict[str, str] | None = None, read: Read | None = None
) -> dict[str, Any]:
    """The whole part for the checkout whose files are ``paths``; ``names`` gives each folder's module."""
    listed = sorted(set(paths))
    named = names or {}
    modules = [{"module": named.get(f, f), "folder": f, **holds(f, listed)} for f in module_folders(listed)]
    totals = {key: sum(1 for row in modules if row[key]) for key in OWN}
    return {"modules": modules, "totals": {"modules": len(modules), **totals}, **tests_share(listed, read)}


def checkout_paths(checkout: Path) -> list[str]:
    """Every file under the checkout's searched folders, relative with forward slashes; caches left out."""
    found = (path for top in SEARCHED for path in (checkout / top).rglob("*"))
    return [p.relative_to(checkout).as_posix() for p in found if p.is_file() and "__pycache__" not in p.parts]


def _name(checkout: Path, folder: str) -> str:
    """The name the folder's ``module.toml`` declares, or the folder itself when it cannot be read."""
    try:
        declared = tomllib.loads((checkout / folder / DECLARATION).read_text(encoding="utf-8"))
    except OSError, tomllib.TOMLDecodeError:
        return folder
    return str(declared.get("module", {}).get("name", folder))


def reader(checkout: Path) -> Read:
    """Reads one listed file of the checkout as it lies on disk."""
    return lambda path: (checkout / path).read_text(encoding="utf-8")


def measure(checkout: Path) -> dict[str, Any]:
    """The part for the checkout at ``checkout``, as it lies on disk."""
    paths = checkout_paths(checkout)
    return measure_paths(paths, {f: _name(checkout, f) for f in module_folders(paths)}, reader(checkout))


def totals_line(part: dict[str, Any] | None) -> str:
    """The one line of totals: how many modules hold each of their own things, and the tests' share."""
    if not part:
        return "module folders: not measured"
    totals = part["totals"]
    share = part.get("share")
    shown = "no test files" if share is None else f"{share}%"
    return (
        f"module folders: {totals['tests']}/{totals['modules']} hold their tests,"
        f" {totals['rules']} their rules, {totals['docs']} their docs, {totals['agents']} their agent file;"
        f" test files inside module folders: {part['in_module_folders']} of {part['test_files']} ({shown})"
    )
