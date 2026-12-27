"""Which test started each ``git`` run in the suite (issue #5090).

A wrapper in ``child_shim/`` stands ahead of the real ``git`` on ``PATH`` and
logs one line per run: the test, the working folder, ``HOME`` and the
arguments. A change the folder snapshot finds under a run's folder or home
names that run's test as its writer.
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
    """Put the wrapper ahead of the real ``git`` on ``PATH``, logging to ``log``."""
    real = shutil.which("git")
    if real is None or str(SHIM_DIR) in os.environ.get("PATH", ""):
        return
    os.environ["DEVORG_REAL_GIT"] = real
    os.environ["DEVORG_GIT_SHIM_LOG"] = str(log)
    os.environ["PATH"] = os.pathsep.join((str(SHIM_DIR), os.environ.get("PATH", "")))


_OFFSET = {"start": 0}


def take() -> list[GitRun]:
    """The runs logged since the last call, from the log :func:`install` set."""
    log = Path(os.environ.get("DEVORG_GIT_SHIM_LOG", os.devnull))
    runs = read(log, _OFFSET["start"]) if log.is_file() else []
    _OFFSET["start"] = log.stat().st_size if log.is_file() else 0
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
    """The one test whose ``git`` ran in or above ``path``, or ``""`` when none or several did."""
    tests = {run.test for run in runs if _inside(path, run.cwd) or _inside(path, run.home)}
    return tests.pop() if len(tests) == 1 else ""


def runs_with_home(runs: list[GitRun], home: str) -> list[GitRun]:
    """The runs whose ``HOME`` was ``home``, such as the operator's real one."""
    return [run for run in runs if run.home and os.path.realpath(run.home) == os.path.realpath(home)]
