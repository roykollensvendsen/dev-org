"""How much of what each module owns already sits in its own folder (issue #5856, epic #5765).

Epic #5765 moves a module's tests, its rules page, its docs and its agent file
into the module's folder. This part of the quality document shows how far that
has come: for each module (a folder with a ``module.toml``), whether its folder
holds a ``tests`` folder with a test file, a rules page (``SPEC.md`` or
``RULES.md``), a ``docs`` folder with a page, and an ``AGENTS.md``; the totals
over all modules; and how many of the test files (``test_*.py`` under
``src/`` or ``tests/``) sit inside a module folder.

It reads only a list of repository-relative paths, so the working tree and a
commit's tree (for the ratchet) are measured the same way. It has no grade.
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

#: The quality document's field that holds this part.
FIELD = "module_folders"
#: What each module row says about its folder, in the order the totals line names them.
PARTS = ("tests", "rules", "docs", "agent")
#: The file names a rules page may have in a module folder.
RULES_PAGES = ("SPEC.md", "RULES.md")
#: The top folders whose files are listed and whose test files are counted.
ROOTS = ("src", "tests")
_SKIPPED = ("__pycache__", ".venv", "node_modules")


def _is_test(path: PurePosixPath) -> bool:
    return path.suffix == ".py" and path.name.startswith("test_") and path.parts[0] in ROOTS


def _parts_of(rest: PurePosixPath) -> set[str]:
    """What one path inside a module folder gives that folder: tests, rules, docs or agent."""
    top, name = rest.parts[0], rest.name
    if len(rest.parts) == 1:
        found = {"rules"} if name in RULES_PAGES else set()
        return found | ({"agent"} if name == "AGENTS.md" else set())
    if top == "tests" and _is_test(PurePosixPath("src", *rest.parts)):
        return {"tests"}
    return {"docs"} if top == "docs" and rest.suffix == ".md" else set()


def _owner(path: PurePosixPath, folders: list[PurePosixPath]) -> PurePosixPath | None:
    """The deepest module folder ``path`` sits in; None when it is in none."""
    for folder in folders:
        if path.is_relative_to(folder):
            return folder
    return None


def _name(folder: PurePosixPath) -> str:
    """The module's dotted name below its package: ``src/dev_org/core/quality`` is ``core.quality``."""
    below = folder.parts[2:] if folder.parts[0] == "src" else ()
    return ".".join(below or folder.parts)


def _share(inside: int, total: int) -> float | None:
    return round(100 * inside / total, 1) if total else None


def _found(
    files: list[PurePosixPath], folders: list[PurePosixPath]
) -> tuple[dict[PurePosixPath, set[str]], int]:
    """What each module folder holds, and how many test files sit in one."""
    found: dict[PurePosixPath, set[str]] = {f: set() for f in folders}
    inside = 0
    for path in files:
        owner = _owner(path, folders)
        if owner is None:
            continue
        found[owner] |= _parts_of(path.relative_to(owner))
        inside += int(_is_test(path))
    return found, inside


def _row(folder: PurePosixPath, held: set[str]) -> dict[str, Any]:
    return {"module": _name(folder), **{p: p in held for p in PARTS}}


def _totals(modules: list[dict[str, Any]]) -> dict[str, int]:
    return {"modules": len(modules), **{p: sum(bool(row[p]) for row in modules) for p in PARTS}}


def from_paths(paths: Iterable[str]) -> dict[str, Any]:
    """The module folders part of the quality document, from repository-relative paths."""
    files = [PurePosixPath(p) for p in paths]
    folders = sorted((f.parent for f in files if f.name == "module.toml"), key=lambda f: -len(f.parts))
    found, inside = _found(files, folders)
    modules = sorted((_row(f, found[f]) for f in folders), key=lambda row: str(row["module"]))
    total = sum(1 for path in files if _is_test(path))
    tests = {"inside": inside, "total": total, "share": _share(inside, total)}
    return {"modules": modules, "totals": _totals(modules), "test_files": tests}


def _listed(checkout: Path) -> list[str]:
    """Every file under the checkout's ``src`` and ``tests`` folders, caches and environments left out."""
    out = []
    for top in ROOTS:
        for path in (checkout / top).rglob("*"):
            rel = path.relative_to(checkout)
            if path.is_file() and not any(p in _SKIPPED or p.startswith(".") for p in rel.parts):
                out.append(rel.as_posix())
    return out


def measure(checkout: Path) -> dict[str, Any]:
    """The module folders part of the checkout as its files stand now."""
    return from_paths(_listed(checkout))


def totals_line(part: dict[str, Any] | None) -> str:
    """The totals in one line, as ``dev-org quality`` prints them and the Quality tab shows them."""
    if not part:
        return "module folders: not measured"
    totals, tests = part["totals"], part["test_files"]
    share = "-" if tests["share"] is None else f"{tests['share']}%"
    owned = ", ".join(f"{p} {totals[p]}" for p in PARTS)
    return (
        f"module folders: {totals['modules']} modules, own {owned};"
        f" test files inside {tests['inside']} of {tests['total']} ({share})"
    )
