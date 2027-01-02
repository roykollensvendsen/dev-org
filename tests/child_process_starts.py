"""The non-Python child processes each test started (DEL-R38, issue #4990).

A child that is not Python, such as ``git`` or a shell script, writes past
every hook in the suite, and it has often exited before the folder snapshot
in ``_live_folders_guard.py`` sees what it changed. Python's audit hook sees
every ``subprocess.Popen`` before the child starts, so this module notes which
test started which program and when. When the snapshot finds a change no hook
saw, it names every test that started such a child since the last clean
snapshot. A Python child is left out: the start-up hook in
``child_guard/sitecustomize.py`` already guards it.

It also notes the first three words of every command a test starts, Python
or not, through ``subprocess`` or ``os``, so the report can list them under a
change only the snapshot saw (issue #5005).
"""

from __future__ import annotations

import contextlib
import os
import pwd
import re
import sys
import tempfile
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
    """The audit hook: note each child a running test starts; never fail the start.

    A fault in the noting is swallowed, so the record can never fail a test by
    itself (issue #5005).
    """
    if event not in _ARGV_AT:
        return
    test = os.environ.get(CURRENT_TEST_ENV)
    if not test:
        return
    # The record is a help to the reader, never a reason to fail a start.
    with contextlib.suppress(Exception):
        _record(test, event, args)


def _record(test: str, event: str, args: tuple[object, ...]) -> None:
    """Note the command a start runs, and, for a non-Python program, the start."""
    _COMMANDS.append(Command(test, first_words(args[_ARGV_AT[event]])))
    if event != "subprocess.Popen":
        return
    program = program_of(args[0], args[1])
    if program and not is_python(program):
        _STARTS.append(Start(test, Path(program).name, time.time()))
        if ran_with_real_home(args[3] if len(args) > 3 else None):
            _REAL_HOME.add(test)


#: The operator's own home folder, from the account rather than ``HOME``, so a
#: suite that moved ``HOME`` still knows the real one (issue #5154).
OPERATOR_HOME = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)

#: The tests that started a non-Python child whose ``HOME`` was the operator's own.
_REAL_HOME: set[str] = set()


def ran_with_real_home(env: object) -> bool:
    """Whether a child started with ``env`` (None: this process's own) has the operator's real home."""
    if not isinstance(env, dict):
        return os.path.realpath(os.environ.get("HOME", "")) == OPERATOR_HOME
    home = env.get("HOME", env.get(b"HOME"))
    return isinstance(home, (str, bytes)) and os.path.realpath(os.fsdecode(home)) == OPERATOR_HOME


def take_real_home() -> tuple[str, ...]:
    """The tests that started a child with the operator's real home since the last take, sorted, then forget them."""
    found = tuple(sorted(_REAL_HOME))
    _REAL_HOME.clear()
    return found


@dataclass(frozen=True)
class Command:
    """One command a test started: the test, and the command's first three words."""

    test: str
    words: str


#: The audit events that start a child, and where each holds the command it runs.
_ARGV_AT = {"subprocess.Popen": 1, "os.system": 0, "os.posix_spawn": 1, "os.spawn": 2}

#: How many words of a command are kept.
_WORDS = 3

#: The commands noted since the last snapshot, in the order they were seen.
_COMMANDS: list[Command] = []


def first_words(argv: object) -> str:
    """A command's first three words, its program named without its folder."""
    if isinstance(argv, (str, bytes)):
        argv = [argv]
    parts = list(argv) if isinstance(argv, (list, tuple)) else []
    words = " ".join(_name(part) for part in parts).split()[:_WORDS]
    if words:
        words[0] = Path(words[0]).name
    return " ".join(words)


def take_commands() -> tuple[str, ...]:
    """Each test and command started since the last snapshot, once each, then forget them.

    Each reads ``<test>: <first three words>``, in the order first seen; the
    folder guard takes them after every test, so none outlives it.
    """
    found = tuple(dict.fromkeys(f"{command.test}: {command.words}" for command in _COMMANDS))
    _COMMANDS.clear()
    return found


#: The variable that names the start file to a Python child, read by its start-up hook.
STARTS_ENV = "DEVORG_CHILD_GUARD_STARTS"

#: Where the Python children of this process note the programs they start,
#: in the session's temporary folder, one file per process (issue #5023).
START_FILE = Path(tempfile.gettempdir()) / f"devorg-child-starts-{os.getpid()}.tsv"

#: How far into each start file the folder guard has read.
_READ_TO: dict[Path, int] = {}


def take_child_starts(start_file: Path | None = None) -> tuple[str, ...]:
    """Each test and program a Python child started since the last take, marked as such.

    Each reads ``<test> (<program>, started by a child)``, sorted, once each.
    """
    path = start_file or START_FILE
    try:
        with path.open("rb") as handle:
            handle.seek(_READ_TO.get(path, 0))
            data = handle.read()
    except OSError:
        return ()
    _READ_TO[path] = _READ_TO.get(path, 0) + len(data)
    rows = (line.split("\t", 1) for line in data.decode(errors="replace").splitlines())
    return tuple(sorted({f"{row[0]} ({row[1]}, started by a child)" for row in rows if len(row) == 2}))


def end_session(start_file: Path | None = None) -> None:
    """Remove the start file at the end of the session, and read from its start again."""
    path = start_file or START_FILE
    path.unlink(missing_ok=True)
    _READ_TO.pop(path, None)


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
    _ENDED.clear()
    _REAL_HOME.clear()
    return found


#: When each test that started a child ended, as the folder guard saw it (issue #5061).
_ENDED: dict[str, float] = {}

#: How far a file's last change may lie outside a child's lifetime and still fit it:
#: the kernel stamps a file from a coarse clock, a few milliseconds behind the real one.
SLACK = 0.05


@dataclass(frozen=True)
class Lifetime:
    """When one non-Python child could have written: from its start to its test's end."""

    test: str
    start: float
    end: float


def finish(test: str, at: float | None = None) -> None:
    """Note that ``test`` ended, which closes the lifetime of every child it started."""
    _ENDED[test] = time.time() if at is None else at


def lifetimes(now: float | None = None) -> list[Lifetime]:
    """The lifetime of each start since the last clean snapshot; an unended test's runs to now."""
    until = time.time() if now is None else now
    return [Lifetime(start.test, start.at, _ENDED.get(start.test, until)) for start in _STARTS]


def writer(changed_at: float | None, lives: list[Lifetime], unknown: tuple[str, ...]) -> tuple[str, str]:
    """The one test whose child was alive when a file changed, or why none could be named.

    ``unknown`` are tests with a child alive whose start is not known here, so
    their lifetime fits every time. The first item is the test, or empty; the
    second is the reason it is empty.
    """
    if changed_at is None:
        return "", "a removed file has no time of change"
    if not lives:
        return "", "no suspect child has a known lifetime"
    fits = {life.test for life in lives if life.start - SLACK <= changed_at <= life.end + SLACK}
    fits.update(unknown)
    if len(fits) == 1:
        return fits.pop(), ""
    if not fits:
        return "", "its time of change fits no suspect child's lifetime"
    return "", "its time of change fits several suspect children: " + ", ".join(sorted(fits))
