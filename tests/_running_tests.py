"""Which tests ran on any worker while a live-folder change appeared (issue #4905).

Under pytest-xdist every worker shares the operator's live folders, so a write
by one worker's child process can show up in another worker's snapshot. Each
worker appends the start and end of every test to a file of its own in a folder
the whole run shares; the folder guard reads them all to name every test that
was running in the window a change appeared in.

A run without xdist has no shared folder, and only its own test is named.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

#: The worker this process is, or ``main`` for a run without xdist.
WORKER = os.environ.get("PYTEST_XDIST_WORKER", "main")


def shared_folder() -> Path | None:
    """The folder every worker of this run writes its windows to, or None alone."""
    run = os.environ.get("PYTEST_XDIST_TESTRUNUID", "")
    if not run:
        return None
    return Path(tempfile.gettempdir()) / f"devorg-running-{run}"


def mark(event: str, test: str, at_ns: int, folder: Path | None = None) -> None:
    """Note that ``test`` started or ended (``event``) at ``at_ns`` on this worker."""
    folder = folder if folder is not None else shared_folder()
    if folder is None:
        return
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{WORKER}.txt").open("a", encoding="utf-8") as log:
        log.write(f"{event}\t{at_ns}\t{test}\n")


def _windows(folder: Path) -> dict[str, tuple[int, int | None]]:
    """Every test's start and end across the workers; the end is None while it runs."""
    windows: dict[str, tuple[int, int | None]] = {}
    for log in sorted(folder.glob("*.txt")):
        for line in log.read_text(encoding="utf-8").splitlines():
            event, at, test = [*line.split("\t", 2), "", ""][:3]
            if event == "start":
                windows[test] = (int(at), None)
            elif event == "end" and test in windows:
                windows[test] = (windows[test][0], int(at))
    return windows


def running_between(own: str, start_ns: int, end_ns: int, folder: Path | None = None) -> list[str]:
    """Every test running on any worker between the two times, ``own`` always among them."""
    folder = folder if folder is not None else shared_folder()
    found = {own}
    if folder is not None and folder.exists():
        for test, (began, ended) in _windows(folder).items():
            if began <= end_ns and (ended is None or ended >= start_ns):
                found.add(test)
    return sorted(found)
