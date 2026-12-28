"""Which test started each ``git`` run in the suite (issue #5090).

A wrapper in ``child_shim/`` stands ahead of the real ``git`` on ``PATH`` and
logs one line per run: the test, the working folder, ``HOME`` and the
arguments. A change the folder snapshot finds under a run's folder or home
names that run's test as its writer. A shell run logged the same way, in
the log ``DEVORG_SHELL_SHIM_LOG`` names, names its test just as a ``git``
run does (issue #5193); the wrapper in ``shell_wrapper/`` writes that log
for every ``sh`` and ``bash`` a test starts by name (issue #5444).
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

SHIM_DIR = Path(__file__).parent / "child_shim"

#: The shell wrapper's folder, and the variable each real shell's path is kept in (issue #5444).
SHELL_DIR = Path(__file__).parent / "shell_wrapper"
SHELLS = {"sh": "DEVORG_REAL_SH", "bash": "DEVORG_REAL_BASH"}


@dataclass(frozen=True)
class GitRun:
    """One ``git`` run the wrapper logged."""

    test: str
    cwd: str
    home: str
    args: str


def install(log: Path) -> None:
    """Put the wrapper ahead of the real ``git`` on ``PATH``, logging to ``log``.

    A run that inherits the wrapper keeps it. A parallel worker shares its
    controller's log; any other run, such as a pytest started inside a test,
    logs to ``log`` (issue #5457). Either way it reads only runs logged from
    now on, never what its parent logged before it started.
    """
    _put_ahead(SHIM_DIR, "DEVORG_GIT_SHIM_LOG", log, {"git": "DEVORG_REAL_GIT"})


def install_shells(log: Path) -> None:
    """Put the wrapper ahead of the real ``sh`` and ``bash`` on ``PATH``, logging to ``log`` (issue #5444).

    Only the suite calls this, so a shell run outside a test never meets the wrapper.
    """
    _put_ahead(SHELL_DIR, "DEVORG_SHELL_SHIM_LOG", log, SHELLS)


def _put_ahead(folder: Path, variable: str, log: Path, reals: dict[str, str]) -> None:
    """Put the wrappers in ``folder`` first on ``PATH``, each real program's path in its variable.

    Nothing changes when none of the real programs is found.
    """
    if str(folder) in os.environ.get("PATH", ""):
        if not os.environ.get("PYTEST_XDIST_WORKER"):
            os.environ[variable] = str(log)
        take()
        return
    found = {name: _real(name, folder) for name in reals}
    if not any(found.values()):
        return
    os.environ.update({reals[name]: real for name, real in found.items() if real})
    os.environ[variable] = str(log)
    os.environ["PATH"] = os.pathsep.join((str(folder), os.environ.get("PATH", "")))


def _real(name: str, folder: Path) -> str | None:
    """The real ``name`` on ``PATH``, or None when it is only a link to the wrapper in ``folder``.

    A test may link a bare ``PATH`` folder's ``sh`` to the wrapper; taken as
    the real shell, the wrapper would start itself for ever.
    """
    found = shutil.which(name)
    if found is None or Path(found).resolve().parent == folder.resolve():
        return None
    return found


#: The variables naming each run log: the ``git`` wrapper's, and a shell
#: wrapper's, which logs its runs in the same four fields (issue #5193).
LOG_VARIABLES = ("DEVORG_GIT_SHIM_LOG", "DEVORG_SHELL_SHIM_LOG")

#: How far each log has been read, by the log's path, so a test that points a
#: variable at a log of its own leaves the suite's place in its log alone.
_OFFSET: dict[str, int] = {}


def take() -> list[GitRun]:
    """The ``git`` and shell runs logged since the last call, from every log a variable names."""
    return [run for variable in LOG_VARIABLES for run in _take_from(variable)]


def _take_from(variable: str) -> list[GitRun]:
    """The runs logged since the last call in the log ``variable`` names."""
    log = Path(os.environ.get(variable, os.devnull))
    if not log.is_file():
        return []
    runs = read(log, _OFFSET.get(str(log), 0))
    _OFFSET[str(log)] = log.stat().st_size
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
