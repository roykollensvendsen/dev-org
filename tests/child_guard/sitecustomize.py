"""The write guard a Python child of a test carries (DEL-R38, issue #4866).

The audit hook in ``tests/conftest.py`` refuses a write to the operator's
dev-org folders, but only inside the test process. The suite puts this folder
on ``PYTHONPATH``, and Python loads ``sitecustomize`` at start, so every Python
child a test starts installs the same refusal here. The child stops at the
write, prints the test and the path on stderr, and adds a line to the log the
suite reads into its session report.

A child also notes each non-Python program it starts in a file the suite
names, so the folder guard can name a grandchild that changed a live folder
and exited before the snapshot (issue #5023).

The settings arrive in environment variables the suite sets; without them
this file does nothing, so a child started outside the suite runs as usual.
"""

from __future__ import annotations

import contextlib
import os
import re
import sys
from pathlib import Path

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


#: The file a child notes each program it starts in, one tab-separated line
#: each: the test and the program (issue #5023).
STARTS_ENV = "DEVORG_CHILD_GUARD_STARTS"

#: A program name that is a Python interpreter, which carries this file itself.
_PYTHON_NAME = re.compile(r"python[0-9.]*")

#: The audit events that start a program, and where each holds the command.
_START_AT = {"subprocess.Popen": 1, "os.system": 0, "os.posix_spawn": 1, "os.spawn": 2, "os.exec": 0}


def started_program(event: str, args: tuple[object, ...]) -> str:
    """The name of the program a start event runs, without its folder, or nothing."""
    command = args[0] if event == "subprocess.Popen" and args[0] else args[_START_AT[event]]
    if isinstance(command, (list, tuple)):
        command = command[0] if command else ""
    if not isinstance(command, (str, bytes, os.PathLike)):
        return ""
    text = os.fsdecode(command)
    # Only ``os.system`` hands over a shell line; every other event a path.
    words = text.split() if event == "os.system" else [text]
    return Path(words[0]).name if words and words[0] else ""


def _note_start(starts: str, event: str, args: tuple[object, ...]) -> None:
    """Add the test and the program to the starts file, unless it is Python."""
    program = started_program(event, args)
    if not program or _PYTHON_NAME.fullmatch(program):
        return
    test = (os.environ.get(TEST_ENV) or "outside any test").replace("\t", " ")
    handle = os.open(starts, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(handle, f"{test}\t{program.replace(chr(9), ' ')}\n".encode())
    finally:
        os.close(handle)


def install_start_notes() -> None:
    """Note each program this child starts, when the suite named the starts file.

    The suite's own audit hook lives in the test process and never sees what a
    child starts in turn; this note lets the folder guard name it (issue #5023).
    A fault in the noting never fails the start.
    """
    starts = os.environ.get(STARTS_ENV)
    if not starts:
        return

    def hook(event: str, args: tuple[object, ...]) -> None:
        if not _ACTIVE[0] or event not in _START_AT:
            return
        with contextlib.suppress(Exception):
            _note_start(starts, event, args)

    sys.addaudithook(hook)


install()
install_start_notes()
