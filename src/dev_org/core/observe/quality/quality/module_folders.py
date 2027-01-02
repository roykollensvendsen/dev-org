"""How much each module's folder holds of its own (issue #5856, epic #5765).

Epic #5765 moves what a module owns into its folder: its tests, its rules
page, its docs and its agent file. This measure shows how far that has come.
A module is a folder under ``src/`` with a ``module.toml``. Its folder holds
its own tests when a test file lies below its ``tests/`` folder, its rules
when a ``SPEC.md`` lies beside the ``module.toml``, its docs when a file lies
below its ``docs/`` folder, and its agent file when an ``AGENTS.md`` lies beside it.

The share counts every test file (``test_*.py``) in the checkout, the shared
``tests/`` folder included, and says how many lie inside a module's folder.
Everything is worked out from a list of paths, so main's tree, read from Git,
is measured the same way as the checkout on disk.
"""

from __future__ import annotations

import tomllib
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

#: The quality document's field that holds this part.
FIELD = "module_folders"
#: The file that makes a folder a module.
DECLARATION = "module.toml"
#: The folders searched for modules and for test files, relative to the checkout.
SEARCHED = ("src", "tests")
#: What a module's folder may hold of its own, by the key the document gives each.
OWN = ("tests", "rules", "docs", "agents")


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


def tests_share(paths: Sequence[str]) -> dict[str, Any]:
    """How many test files there are, how many lie in a module's folder, and that share in percent."""
    folders = module_folders(paths)
    tests = [p for p in paths if _is_test(p)]
    inside = sum(1 for p in tests if any(_within(p, f) for f in folders))
    share = round(100 * inside / len(tests), 1) if tests else None
    return {"test_files": len(tests), "in_module_folders": inside, "share": share}


def measure_paths(paths: Iterable[str], names: dict[str, str] | None = None) -> dict[str, Any]:
    """The whole part for the checkout whose files are ``paths``; ``names`` gives each folder's module."""
    listed = sorted(set(paths))
    named = names or {}
    modules = [{"module": named.get(f, f), "folder": f, **holds(f, listed)} for f in module_folders(listed)]
    totals = {key: sum(1 for row in modules if row[key]) for key in OWN}
    return {"modules": modules, "totals": {"modules": len(modules), **totals}, **tests_share(listed)}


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


def measure(checkout: Path) -> dict[str, Any]:
    """The part for the checkout at ``checkout``, as it lies on disk."""
    paths = checkout_paths(checkout)
    return measure_paths(paths, {f: _name(checkout, f) for f in module_folders(paths)})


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
