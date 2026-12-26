"""Watch a Python child of a test for writes to the operator's folders (DEL-R38).

The suite puts this folder first on ``PYTHONPATH``, so every Python process a
test starts imports this file at start-up. When the report variable names a
file, an audit hook refuses each write into the watched folders and appends
one line to that file: the event, the path and the child's command line,
separated by tabs. The parent test reads the file and fails on it.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPORT_ENV = "DEVORG_CHILD_AUDIT_REPORT"
FOLDERS_ENV = "DEVORG_CHILD_AUDIT_FOLDERS"
ALLOWED_ENV = "DEVORG_CHILD_AUDIT_ALLOWED"

_CHANGING = frozenset({"os.remove", "os.rename", "os.mkdir", "os.rmdir", "os.truncate", "shutil.rmtree"})
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND


def _targets(event: str, args: tuple[object, ...]) -> tuple[object, ...]:
    """The paths an audit event would change, or none."""
    if event == "open":
        path, mode, flags = args
        by_mode = bool(mode) and any(c in str(mode) for c in "wax+")
        by_flags = isinstance(flags, int) and bool(flags & _WRITE_FLAGS)
        return (path,) if by_mode or by_flags else ()
    return args[:2] if event in _CHANGING else ()


def _inside(resolved: str, folders: tuple[str, ...]) -> bool:
    """Whether a resolved path is one of the folders or lies inside one."""
    return any(resolved == f or resolved.startswith(f + os.sep) for f in folders)


def _watched(path: object, folders: tuple[str, ...], allowed: tuple[str, ...]) -> bool:
    """Whether a path lies in a watched folder and outside the suite's own folders."""
    if not isinstance(path, (str, bytes, os.PathLike)):
        return False
    resolved = os.path.realpath(os.fsdecode(path))
    return _inside(resolved, folders) and not _inside(resolved, allowed)


def _folders(name: str) -> tuple[str, ...]:
    """The folders a variable lists, separated like ``PATH``."""
    return tuple(f for f in os.environ.get(name, "").split(os.pathsep) if f)


def install(report: str, folders: tuple[str, ...], allowed: tuple[str, ...]) -> None:
    """Add the hook that refuses and reports writes into the watched folders."""
    writing = [False]

    def hook(event: str, args: tuple[object, ...]) -> None:
        if writing[0]:
            return
        for target in _targets(event, args):
            if not _watched(target, folders, allowed):
                continue
            writing[0] = True
            try:
                with Path(report).open("a", encoding="utf-8") as out:
                    line = "\t".join((event, os.fsdecode(target), " ".join(sys.orig_argv)))  # type: ignore[arg-type]
                    out.write(line + "\n")
            finally:
                writing[0] = False
            message = f"a test's child may not change the operator's dev-org folders: {target}"
            raise PermissionError(message)

    sys.addaudithook(hook)


_REPORT = os.environ.get(REPORT_ENV)
if _REPORT:
    install(_REPORT, _folders(FOLDERS_ENV), _folders(ALLOWED_ENV))
