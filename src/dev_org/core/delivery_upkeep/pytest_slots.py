"""Which test run folders are finished, and how full /tmp's file slots are (issue #4955).

A file system has a fixed number of file slots (inodes), one per file or
folder. On 27 Dec single test runs held 125,000 files each and /tmp ran out
of slots long before it ran out of bytes. The sweep in ``pytest_sweep`` asks
this module how many slots are in use and which run folders no running
process still needs.
"""

from __future__ import annotations

import dataclasses
import os
import pathlib

#: Above this share of /tmp's file slots in use, finished runs go oldest first.
SLOTS_HIGH_PCT = 60.0

#: The slot sweep stops once use is under this share.
SLOTS_LOW_PCT = 50.0

PROC = pathlib.Path("/proc")


def slots_used_pct(folder: pathlib.Path) -> float | None:
    """The share of file slots in use on ``folder``'s file system; None when it keeps no count."""
    try:
        stats = os.statvfs(folder)
    except OSError:
        return None
    if stats.f_files <= 0:
        return None
    return 100.0 * (stats.f_files - stats.f_ffree) / stats.f_files


@dataclasses.dataclass(frozen=True)
class LiveTests:
    """What running processes hold: how many are test runs, and each path open or worked in."""

    running: int = 0
    paths: frozenset[str] = frozenset()


def _links(pid: pathlib.Path) -> list[str]:
    """The working folder and every open file of one process; what cannot be read is left out."""
    try:
        fds = list((pid / "fd").iterdir())
    except OSError:
        fds = []
    targets: list[str] = []
    for link in [pid / "cwd", *fds]:
        try:
            targets.append(str(link.readlink()))
        except OSError:
            continue
    return targets


def _is_test_run(pid: pathlib.Path) -> bool:
    """Whether the process's command line names the test runner."""
    try:
        return b"pytest" in (pid / "cmdline").read_bytes()
    except OSError:
        return False


def live_tests(proc: pathlib.Path = PROC) -> LiveTests | None:
    """Read every process under ``proc``; None when the process table cannot be read."""
    try:
        pids = [p for p in proc.iterdir() if p.name.isdigit()]
    except OSError:
        return None
    running = sum(_is_test_run(p) for p in pids)
    return LiveTests(running, frozenset(path for p in pids for path in _links(p)))


def in_use(folder: pathlib.Path, paths: frozenset[str]) -> bool:
    """Whether a live process has ``folder`` or something in it open, or works in it."""
    real = os.path.realpath(folder)
    return any(p == real or p.startswith(real + os.sep) for p in paths)


def _mtime(folder: pathlib.Path) -> float:
    """When ``folder`` last changed; unreadable counts as newest, so it goes last."""
    try:
        return folder.stat().st_mtime
    except OSError:
        return float("inf")


def finished_runs(runs: list[pathlib.Path], live: LiveTests) -> list[pathlib.Path]:
    """The ``runs`` that may go, oldest first.

    The newest ``pytest-N`` folder per running test process stays, since a run
    does not keep its own folder open; so does every folder a process holds.
    """
    ordered = sorted(runs, key=_mtime)
    named = [f for f in ordered if f.name.startswith("pytest-")]
    kept = set(named[max(0, len(named) - live.running) :])
    return [f for f in ordered if f not in kept and not in_use(f, live.paths)]
