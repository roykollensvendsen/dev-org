"""Find a folder's tests from their source and give each one a time (issue #3352).

The time ceiling of the terminal view's tests sums the committed durations
file, which has no entry for a test that was never measured. These helpers
read the test files themselves, so such a test is still counted, at a stated
default time.
"""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def _names_in(body: list[ast.stmt]) -> list[str]:
    """The pytest test names a module defines: test functions and methods of Test classes."""
    names: list[str] = []
    for node in body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test"):
            names.append(node.name)
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            names.extend(f"{node.name}::{name}" for name in _names_in(node.body))
    return names


def file_test_ids(root: Path, path: Path) -> list[str]:
    """The ids of the tests one file defines, as ``file::name`` from ``root``."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    relative = path.relative_to(root).as_posix()
    return [f"{relative}::{name}" for name in _names_in(tree.body)]


def view_test_ids(root: Path, folders: list[str]) -> list[str]:
    """The ids of every test in the listed folders and files."""
    ids: list[str] = []
    for entry in folders:
        path = root / entry
        files = [path] if path.is_file() else sorted(path.rglob("test_*.py"))
        for file in files:
            ids.extend(file_test_ids(root, file))
    return ids


def untimed_ids(known: dict[str, float], ids: list[str]) -> list[str]:
    """The ``ids`` that ``known`` has no time for.

    A parametrized test is recorded once per case, as ``id[case]``; any such
    entry counts as its time.
    """
    timed = {name.split("[", 1)[0] for name in known}
    return [test_id for test_id in ids if test_id not in timed]


def counted_durations(
    known: dict[str, float], ids: list[str], default: float
) -> tuple[dict[str, float], list[str]]:
    """Each test's recorded times, ``default`` for a test with none, and the ids that took it."""
    guessed = untimed_ids(known, ids)
    return {**known, **dict.fromkeys(guessed, default)}, guessed
