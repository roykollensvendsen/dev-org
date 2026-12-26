"""Refuse a Python child process's write to the operator's dev-org folders (DEL-R38).

The suite's conftest puts this folder on ``PYTHONPATH``, so every Python
process a test starts imports this file at start-up and carries the same
kind of audit hook the test's own process has. The folders, the suite's own
places and the running test come from environment settings the conftest sets.
"""

from __future__ import annotations

import os
import sys

FOLDERS_ENV = "DEVORG_GUARDED_FOLDERS"
SUITE_PLACES_ENV = "DEVORG_GUARDED_SUITE_PLACES"
TEST_ENV = "DEVORG_GUARDED_TEST"

_CHANGING_EVENTS = frozenset(
    {"os.remove", "os.rename", "os.mkdir", "os.rmdir", "os.truncate", "shutil.rmtree"}
)
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND


def _split(name: str) -> tuple[str, ...]:
    return tuple(part for part in os.environ.get(name, "").split(os.pathsep) if part)


_FOLDERS = _split(FOLDERS_ENV)
_SUITE_PLACES = _split(SUITE_PLACES_ENV)


#: Cleared by the suite's conftest when it loads in this process: its own
#: hook then refuses and records the write, and fails the test by name.
ACTIVE = [True]


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder + os.sep)


def guarded(path: object) -> bool:
    """Whether a path lies in an operator folder and outside the suite's own places."""
    if not isinstance(path, (str, bytes, os.PathLike)):
        return False
    try:
        resolved = os.path.realpath(os.fsdecode(path))
    except TypeError, ValueError:
        return False
    if any(_inside(resolved, place) for place in _SUITE_PLACES):
        return False
    return any(_inside(resolved, folder) for folder in _FOLDERS)


def _targets(event: str, args: tuple[object, ...]) -> tuple[object, ...]:
    if event == "open":
        _path, mode, flags = args
        if any(c in str(mode or "") for c in "wax+"):
            return args[:1]
        return args[:1] if isinstance(flags, int) and flags & _WRITE_FLAGS else ()
    return args[:2] if event in _CHANGING_EVENTS else ()


def refuse_operator_writes(event: str, args: tuple[object, ...]) -> None:
    """Audit hook: refuse a change to an operator folder, naming the file and the test."""
    if not ACTIVE[0]:
        return
    for target in _targets(event, args):
        if guarded(target):
            test = os.environ.get(TEST_ENV) or "an unknown test"
            message = f"a child process of {test} may not change the operator's dev-org folders: {target}"
            raise PermissionError(message)


if _FOLDERS:
    sys.addaudithook(refuse_operator_writes)
