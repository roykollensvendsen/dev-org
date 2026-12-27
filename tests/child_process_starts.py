"""The non-Python child processes each test started (DEL-R38, issue #4990).

A child that is not Python, such as ``git`` or a shell script, writes past
every hook in the suite, and it has often exited before the folder snapshot
in ``_live_folders_guard.py`` sees what it changed. Python's audit hook sees
every ``subprocess.Popen`` before the child starts, so this module notes which
test started which program and when. When the snapshot finds a change no hook
saw, it names every test that started such a child since the last clean
snapshot. A Python child is left out: the start-up hook in
``child_guard/sitecustomize.py`` already guards it.
"""

from __future__ import annotations

import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

#: The variable that names the running test, set by ``conftest.py``.
CURRENT_TEST_ENV = "DEVORG_CHILD_GUARD_TEST"

#: A program name that is a Python interpreter: ``python``, ``python3``, ``python3.12``.
_PYTHON_NAME = re.compile(r"python[0-9.]*")


@dataclass(frozen=True)
class Start:
    """One non-Python child a test started: the test, the program, and when."""

    test: str
    program: str
    at: float


#: The starts noted since the last clean snapshot, in the order they were seen.
_STARTS: list[Start] = []


def program_of(executable: object, args: object) -> str:
    """The program a ``subprocess.Popen`` event starts, as a plain name."""
    if executable:
        return _name(executable)
    if isinstance(args, (str, bytes)):
        return _name(args).split(" ", 1)[0]
    if isinstance(args, (list, tuple)) and args:
        return _name(args[0])
    return ""


def _name(value: object) -> str:
    """A path or name as text, whether it came as text, bytes or a path."""
    if isinstance(value, (str, bytes, os.PathLike)):
        return os.fsdecode(value)
    return str(value)


def is_python(program: str) -> bool:
    """Whether a program is a Python interpreter, which the start-up hook covers."""
    if not program:
        return False
    if os.path.realpath(program) == os.path.realpath(sys.executable):
        return True
    return _PYTHON_NAME.fullmatch(Path(program).name) is not None


def note(event: str, args: tuple[object, ...]) -> None:
    """The audit hook: note a non-Python child a running test starts."""
    if event != "subprocess.Popen":
        return
    test = os.environ.get(CURRENT_TEST_ENV)
    if not test:
        return
    program = program_of(args[0], args[1])
    if program and not is_python(program):
        _STARTS.append(Start(test, Path(program).name, time.time()))


def starts() -> list[Start]:
    """A copy of the starts noted since the last clean snapshot."""
    return list(_STARTS)


def take() -> tuple[str, ...]:
    """Each test and program started since the last snapshot, then forget them.

    The folder guard takes them after every snapshot: a clean one drops them,
    since none left a trace, and a changed one names them. Each reads
    ``<test> (<program>)``, sorted, once each.
    """
    found = tuple(sorted({f"{start.test} ({start.program})" for start in _STARTS}))
    _STARTS.clear()
    return found
