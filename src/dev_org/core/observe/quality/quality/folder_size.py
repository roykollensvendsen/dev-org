"""How many entries each source folder holds, the most it may hold, and which ones are full.

ADR-DEV-047, rule 4 (issue #6342): a folder you scan on screen stays short.
``tests/test_folder_size.py`` in this folder fails a folder above its count, and the delivery
brief names the full folders among an issue's expected files before the engine
adds a file there (issue #6593). Both read the counts below, so they cannot differ.
"""

from __future__ import annotations

import pathlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

#: Above this many entries a folder is reported, but passes.
WARN_ABOVE = 20
#: Above this many entries a folder fails, unless the allow-list holds it.
FAIL_ABOVE = 30
#: Folders of tests and of saved screen pictures, which nobody scans as part of the map.
NOT_COUNTED = frozenset({"tests", "snapshots"})
#: Where dev-org's own source folders sit in a checkout; the names below start at ``dev_org``.
SOURCE = pathlib.PurePosixPath("src")

#: The source folders longer than 30 entries on 31.12.2026, at that count. A count may fall,
#: never rise; an entry whose folder is gone or back at 30 or under is dropped from the list.
ALLOWED: dict[str, int] = {
    # Measured again after the scripted move of ADR-DEV-047.
    "dev_org/adapters/agents": 47,
    "dev_org/core/delivery/steps/delivery": 53,
    "dev_org/core/observe/flow/flow": 50,
    "dev_org/entries/commands": 77,
    "dev_org/entries/tui": 42,
}


def skipped(name: str) -> bool:
    """A cache or hidden entry, which nobody reads in the folder."""
    return name.startswith(".") or name == "__pycache__"


def counted(name: pathlib.PurePath) -> bool:
    """Whether a folder is part of the map: no cache, hidden, test or snapshot folder on its path."""
    return not any(skipped(part) or part in NOT_COUNTED for part in name.parts)


def leftover(entry: pathlib.Path) -> bool:
    """A folder that holds only caches, as a checkout leaves behind after its files moved away."""
    return entry.is_dir() and all(skipped(child.name) or leftover(child) for child in entry.iterdir())


def entries(folder: pathlib.Path) -> int:
    """How many entries a folder holds, leaving out caches, hidden ones and leftover cache folders."""
    return sum(1 for entry in folder.iterdir() if not skipped(entry.name) and not leftover(entry))


def folder_sizes(src: pathlib.Path) -> dict[str, int]:
    """Each source folder under ``src`` and ``src`` itself, named from its parent, by its entries."""
    folders = [src, *(path for path in src.rglob("*") if path.is_dir())]
    sizes = {}
    for folder in folders:
        name = folder.relative_to(src.parent)
        if counted(name):
            sizes[name.as_posix()] = entries(folder)
    return sizes


def limit(name: str, allowed: dict[str, int]) -> int:
    """The most entries a folder may hold: its allowed count, or the failing limit."""
    return allowed.get(name, FAIL_ABOVE)


def too_long(sizes: dict[str, int], allowed: dict[str, int]) -> list[str]:
    """Each folder above the failing limit and above its allowed count."""
    return [
        f"{name}: {count} entries, at most {limit(name, allowed)}"
        for name, count in sorted(sizes.items())
        if count > limit(name, allowed)
    ]


def stale_allowances(sizes: dict[str, int], allowed: dict[str, int]) -> list[str]:
    """Each allow-list entry whose folder is gone or no longer above the failing limit."""
    return sorted(name for name in allowed if sizes.get(name, 0) <= FAIL_ABOVE)


def long_folders(sizes: dict[str, int]) -> list[str]:
    """Each folder above the warning limit, as ``name (count)``."""
    return [f"{name} ({count})" for name, count in sorted(sizes.items()) if count > WARN_ABOVE]


def _source_folder(path: str) -> pathlib.PurePosixPath | None:
    """The folder of a source file, named from ``src``, or None for a file outside dev-org's source."""
    parent = pathlib.PurePosixPath(path).parent
    if not parent.is_relative_to(SOURCE / "dev_org"):
        return None
    name = parent.relative_to(SOURCE)
    return name if counted(name) else None


def full_folders(paths: Iterable[str], root: pathlib.Path, allowed: dict[str, int] = ALLOWED) -> list[str]:
    """Each existing source folder holding one of ``paths`` whose entries are at or above its limit."""
    full = set()
    for path in paths:
        name = _source_folder(path)
        folder = root / SOURCE / str(name)
        if name is not None and folder.is_dir() and entries(folder) >= limit(name.as_posix(), allowed):
            full.add(f"{SOURCE / name}")
    return sorted(full)


def full_folder_note(paths: Iterable[str], root: pathlib.Path, allowed: dict[str, int] = ALLOWED) -> str:
    """The brief's lines naming each full folder among ``paths``; empty when none is full."""
    lines = [
        f"- `{folder}`: this folder is full: add no new file here. Extend an existing file, "
        "or place the new one in another folder."
        for folder in full_folders(paths, root, allowed)
    ]
    if not lines:
        return ""
    return "\n\nFolders at their most entries (ADR-DEV-047, rule 4):\n" + "\n".join(lines)
