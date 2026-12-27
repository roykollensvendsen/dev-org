"""The write guard a Python child of a test carries (DEL-R38, issue #4866).

The audit hook in ``tests/conftest.py`` refuses a write to the operator's
dev-org folders, but only inside the test process. The suite puts this folder
on ``PYTHONPATH``, and Python loads ``sitecustomize`` at start, so every Python
child a test starts installs the same refusal here. The child stops at the
write, prints the test and the path on stderr, and adds a line to the log the
suite reads into its session report.

The settings arrive in environment variables the suite sets; without them
this file does nothing, so a child started outside the suite runs as usual.
"""

from __future__ import annotations

import os
import sys

#: The operator's folders, joined with ``os.pathsep``.
FOLDERS_ENV = "DEVORG_CHILD_GUARD_FOLDERS"
#: Folders that stay allowed inside them: the suite's checkout and scratch.
ALLOWED_ENV = "DEVORG_CHILD_GUARD_ALLOWED"
#: The id of the test that is running.
TEST_ENV = "DEVORG_CHILD_GUARD_TEST"
#: The file a refused write is logged to, one tab-separated line each:
#: the event, the path, the test and the child's command line.
LOG_ENV = "DEVORG_CHILD_GUARD_LOG"

_CHANGING = frozenset({"os.remove", "os.rename", "os.mkdir", "os.rmdir", "os.truncate", "shutil.rmtree"})
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND


def _split(name: str) -> tuple[str, ...]:
    """The folders an environment variable lists, without empty parts."""
    return tuple(part for part in os.environ.get(name, "").split(os.pathsep) if part)


def _within(path: str, folder: str) -> bool:
    """Whether ``path`` is ``folder`` or lies under it."""
    return path == folder or path.startswith(folder + os.sep)


def guarded(path: str, folders: tuple[str, ...], allowed: tuple[str, ...]) -> bool:
    """Whether a resolved path lies in an operator folder and not in an allowed one.

    An allowed folder only exempts what lies under it when it is itself inside
    the operator folder, so an operator folder a test placed in its own
    scratch still refuses.
    """
    for folder in folders:
        if not _within(path, folder):
            continue
        if not any(_within(path, room) and _within(room, folder) for room in allowed):
            return True
    return False


def _targets(event: str, args: tuple[object, ...]) -> tuple[object, ...]:
    """The paths an audit event would change, or none."""
    if event == "open":
        _path, mode, flags = args
        writes = bool(mode) and any(c in str(mode) for c in "wax+")
        return (args[0],) if writes or (isinstance(flags, int) and flags & _WRITE_FLAGS) else ()
    return args[:2] if event in _CHANGING else ()


def _resolved(target: object) -> str | None:
    """The real path an audit argument names, or None when it is no path."""
    if not isinstance(target, (str, bytes, os.PathLike)):
        return None
    try:
        return os.path.realpath(os.fsdecode(target))
    except TypeError, ValueError:
        return None


def command_line() -> str:
    """The child's command line on one line, so it fits one field of the log (issue #4894)."""
    return " ".join(sys.orig_argv).replace("\t", " ").replace("\n", " ")


def _refuse(event: str, path: str) -> None:
    """Log the write with the child's command line, name the test and the path on stderr, and stop it."""
    test = os.environ.get(TEST_ENV) or "outside any test"
    log = os.environ.get(LOG_ENV)
    if log:
        handle = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(handle, f"{event}\t{path}\t{test}\t{command_line()}\n".encode())
        finally:
            os.close(handle)
    message = f"test {test} may not change the operator's dev-org folders from a child process: {path}"
    sys.stderr.write(message + "\n")
    raise PermissionError(message)


#: Whether this process still needs the guard; a test process has its own.
_ACTIVE = [True]


def stand_down() -> None:
    """Leave the refusing to the suite's own hook, in a process that runs the suite.

    A nested pytest loads this file too; refusing first would hide the write
    from the suite's hook, which records it and fails the test by name.
    """
    _ACTIVE[0] = False


def install() -> None:
    """Add the audit hook when the suite named the folders to guard."""
    folders = _split(FOLDERS_ENV)
    if not folders:
        return
    allowed = _split(ALLOWED_ENV)

    def hook(event: str, args: tuple[object, ...]) -> None:
        if not _ACTIVE[0]:
            return
        for target in _targets(event, args):
            path = _resolved(target)
            if path is not None and guarded(path, folders, allowed):
                _refuse(event, path)

    sys.addaudithook(hook)


install()
