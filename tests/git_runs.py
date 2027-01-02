"""Which test started each ``git`` run in the suite (issue #5090).

A wrapper in ``child_shim/`` stands ahead of the real ``git`` on ``PATH`` and
logs one line per run: the test, the working folder, ``HOME`` and the
arguments. A change the folder snapshot finds under a run's folder or home
names that run's test as its writer. A shell run logged the same way, in
the log ``DEVORG_SHELL_SHIM_LOG`` names, names its test just as a ``git``
run does (issue #5193).
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, replace
from pathlib import Path

SHIM_DIR = Path(__file__).parent / "child_shim"


@dataclass(frozen=True)
class GitRun:
    """One ``git`` run the wrapper logged."""

    test: str
    cwd: str
    home: str
    args: str
    #: When the run started and ended, in nanoseconds; 0 when not logged (issue #5020).
    start: int = 0
    end: int = 0
    #: The wrapped program, known from the log the run was read from.
    program: str = ""

    def journal_line(self) -> str:
        """``<test>: <program> <arguments> (ran <start>-<end> ns)``, for the folder report."""
        command = f"{self.program} {self.args}".strip()
        return f"{self.test or 'outside any test'}: {command} (ran {self.start}-{self.end} ns)"


def install(log: Path) -> None:
    """Put the wrapper ahead of the real ``git`` on ``PATH``, logging to ``log``.

    A run that inherits the wrapper keeps it. A parallel worker shares its
    controller's log; any other run, such as a pytest started inside a test,
    logs to ``log`` (issue #5457). Either way it reads only runs logged from
    now on, never what its parent logged before it started.
    """
    if str(SHIM_DIR) in os.environ.get("PATH", ""):
        if not os.environ.get("PYTEST_XDIST_WORKER"):
            _log_to(log)
        take()
        return
    real = shutil.which("git")
    if real is None:
        return
    os.environ["DEVORG_REAL_GIT"] = real
    os.environ["DEVORG_REAL_SH"] = shutil.which("sh") or "/bin/sh"
    _log_to(log)
    os.environ["PATH"] = os.pathsep.join((str(SHIM_DIR), os.environ.get("PATH", "")))


def _log_to(log: Path) -> None:
    """Log ``git`` runs to ``log``, and journal shell runs beside it (issue #5020)."""
    os.environ["DEVORG_GIT_SHIM_LOG"] = str(log)
    os.environ[JOURNAL_VARIABLE] = str(log.with_suffix(".sh.log"))


#: The variables naming each run log: the ``git`` wrapper's, and a shell
#: wrapper's, which logs its runs in the same four fields (issue #5193).
LOG_VARIABLES = ("DEVORG_GIT_SHIM_LOG", "DEVORG_SHELL_SHIM_LOG")

#: The variable naming the suite's shell journal: its runs are listed under a
#: folder change but never name a writer, as a shell runs from any folder (issue #5020).
JOURNAL_VARIABLE = "DEVORG_SHELL_SHIM_JOURNAL"

_OFFSET: dict[str, int] = {}


def take_journal() -> list[GitRun]:
    """The shell runs journalled since the last call."""
    return _take_from(JOURNAL_VARIABLE)


def take() -> list[GitRun]:
    """The ``git`` and shell runs logged since the last call, from every log a variable names."""
    return [run for variable in LOG_VARIABLES for run in _take_from(variable)]


def _take_from(variable: str) -> list[GitRun]:
    """The runs logged since the last call in the log ``variable`` names."""
    log = Path(os.environ.get(variable, os.devnull))
    runs = read(log, _OFFSET.get(variable, 0)) if log.is_file() else []
    _OFFSET[variable] = log.stat().st_size if log.is_file() else 0
    return [replace(run, program=_PROGRAMS[variable]) for run in runs]


#: The program whose runs each log variable's log holds.
_PROGRAMS = {"DEVORG_GIT_SHIM_LOG": "git", "DEVORG_SHELL_SHIM_LOG": "sh", JOURNAL_VARIABLE: "sh"}


def read(log: Path, start: int = 0) -> list[GitRun]:
    """The runs logged in ``log`` from byte ``start`` on."""
    if not log.exists():
        return []
    with log.open("rb") as handle:
        handle.seek(start)
        lines = handle.read().decode(errors="replace").splitlines()
    return [_parse(line) for line in lines if line.count("\t") >= 3]


_TIMED = re.compile(r"(?P<args>.*)\t(?P<start>\d+)\t(?P<end>\d+)")


def _parse(line: str) -> GitRun:
    """One logged run; its two time fields are optional, as an older wrapper wrote none."""
    test, cwd, home, rest = line.split("\t", 3)
    timed = _TIMED.fullmatch(rest)
    if timed is None:
        return GitRun(test, cwd, home, rest)
    return GitRun(test, cwd, home, timed["args"], int(timed["start"]), int(timed["end"]))


def started_by(runs: list[GitRun], changed_at: int | None) -> tuple[str, ...]:
    """The runs that started no later than a change at ``changed_at`` ns, each as a journal line.

    ``runs`` are the runs since the last folder check, so these are the
    commands that ran between that check and the change (issue #5020). A
    change of unknown time keeps every timed run.
    """
    timed = [run for run in runs if run.start]
    return tuple(run.journal_line() for run in timed if changed_at is None or run.start <= changed_at)


def _inside(path: str, folder: str) -> bool:
    """Whether ``path`` is ``folder`` or lies under it."""
    if not folder:
        return False
    real = os.path.realpath(folder)
    return os.path.realpath(path) == real or os.path.realpath(path).startswith(real + os.sep)


def writer(path: str, runs: list[GitRun]) -> str:
    """The one test whose ``git`` or shell ran in or above ``path``, or ``""`` when none or several did."""
    tests = {run.test for run in runs if _inside(path, run.cwd) or _inside(path, run.home)}
    return tests.pop() if len(tests) == 1 else ""


def runs_with_home(runs: list[GitRun], home: str) -> list[GitRun]:
    """The runs whose ``HOME`` was ``home``, such as the operator's real one."""
    return [run for run in runs if run.home and os.path.realpath(run.home) == os.path.realpath(home)]
