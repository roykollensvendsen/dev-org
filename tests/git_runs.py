"""Which test started each ``git`` run in the suite (issue #5090).

A wrapper in ``child_shim/`` stands ahead of the real ``git`` on ``PATH`` and
logs one line per run: the test, the working folder, ``HOME`` and the
arguments. A change the folder snapshot finds under a run's folder or home
names that run's test as its writer. The ``sh`` and ``bash`` wrappers log a
shell run the same way, in the log ``DEVORG_SHELL_SHIM_LOG`` names, and it
names its test just as a ``git`` run does (issues #5193, #5568).
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

SHIM_DIR = Path(__file__).parent / "child_shim"


@dataclass(frozen=True)
class GitRun:
    """One ``git`` run the wrapper logged."""

    test: str
    cwd: str
    home: str
    args: str


def install(log: Path) -> None:
    """Put the wrappers ahead of the real ``git``, ``sh`` and ``bash`` on ``PATH``, logging to ``log``.

    ``git`` runs go to ``log``, shell runs to the log beside it that
    :func:`shell_log` names (issue #5568). A run that inherits the wrappers
    keeps them. A parallel worker shares its controller's logs; any other
    run, such as a pytest started inside a test, logs to its own (issue
    #5457). Either way it reads only runs logged from now on, never what its
    parent logged before it started.
    """
    if str(SHIM_DIR) in os.environ.get("PATH", ""):
        if not os.environ.get("PYTEST_XDIST_WORKER"):
            _log_to(log)
        take()
        return
    real = real_program("git")
    if real is None:
        return
    os.environ["DEVORG_REAL_GIT"] = real
    for shell in ("sh", "bash"):
        os.environ[f"DEVORG_REAL_{shell.upper()}"] = real_program(shell) or f"/bin/{shell}"
    _log_to(log)
    os.environ["PATH"] = os.pathsep.join((str(SHIM_DIR), os.environ.get("PATH", "")))


def real_program(program: str) -> str | None:
    """The real ``program`` on ``PATH``, past any wrapper folder already on it.

    A pytest run in a copy of this repository finds the outer suite's wrapper
    first; naming that wrapper as the real program would make it run itself
    forever.
    """
    folders = [
        part for part in os.environ.get("PATH", "").split(os.pathsep) if Path(part).name != SHIM_DIR.name
    ]
    return shutil.which(program, path=os.pathsep.join(folders))


def shell_log(log: Path) -> Path:
    """The shell run log that goes with the ``git`` run log ``log``."""
    return log.with_name(f"{log.stem}-shell{log.suffix}")


def _log_to(log: Path) -> None:
    """Let the ``git`` wrapper log to ``log`` and the shell wrappers to the log beside it."""
    os.environ["DEVORG_GIT_SHIM_LOG"] = str(log)
    os.environ["DEVORG_SHELL_SHIM_LOG"] = str(shell_log(log))


#: The variables naming each run log: the ``git`` wrapper's, and a shell
#: wrapper's, which logs its runs in the same four fields (issue #5193).
LOG_VARIABLES = ("DEVORG_GIT_SHIM_LOG", "DEVORG_SHELL_SHIM_LOG")

_OFFSET: dict[str, int] = {}


def take() -> list[GitRun]:
    """The ``git`` and shell runs logged since the last call, from every log a variable names."""
    return [run for variable in LOG_VARIABLES for run in _take_from(variable)]


def _take_from(variable: str) -> list[GitRun]:
    """The runs logged since the last call in the log ``variable`` names."""
    log = Path(os.environ.get(variable, os.devnull))
    runs = read(log, _OFFSET.get(variable, 0)) if log.is_file() else []
    _OFFSET[variable] = log.stat().st_size if log.is_file() else 0
    return runs


def read(log: Path, start: int = 0) -> list[GitRun]:
    """The runs logged in ``log`` from byte ``start`` on."""
    if not log.exists():
        return []
    with log.open("rb") as handle:
        handle.seek(start)
        lines = handle.read().decode(errors="replace").splitlines()
    return [GitRun(*line.split("\t", 3)) for line in lines if line.count("\t") >= 3]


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
