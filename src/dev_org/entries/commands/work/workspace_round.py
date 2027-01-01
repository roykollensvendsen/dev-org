"""The loop removes closed issues' worktrees each round and sweeps once a night (issue #1788).

The sweep behind ``dev_org.core.delivery.attempts.delivery_upkeep.sweep`` knows only plain callables;
this module wires them for the running loop: git through ``git_run``, the
open issues from ``gh``, and "running" as a worktree touched in the last two
hours. When the open issues cannot be read, nothing counts as closed, so a
failing ``gh`` never removes a live worktree.

A draining loop and the fresh loop beside it both run this round. One lock
file lets one of them sweep at a time; the other skips its round, so no loop
tags or reads a worktree the other is removing (seen 22 December).
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import shutil
import subprocess
import tempfile
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from dev_org.core.delivery.attempts.delivery_upkeep.pytest_sweep import PytestSweep, sweep_old_pytest_runs
from dev_org.core.delivery.attempts.delivery_upkeep.sweep import (
    TMP_SWEPT_EVENT,
    SweepPorts,
    WorkspaceSweep,
    issue_of,
)
from dev_org.entries.cli import file_slots
from dev_org.foundation.state import forms
from dev_org.foundation.support.git_run import run_git
from dev_org.service.hosts import gh_app_run

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Iterator

#: A worktree touched this recently is held by a running delivery.
_HELD_SECONDS: Final = 2 * 3600
#: The local hours in which the night's full sweep may run.
_NIGHT_HOURS: Final = range(1, 6)


def open_issues(repo: str) -> set[str] | None:
    """The numbers of the repository's open issues, or None when they cannot be read."""
    command = [
        shutil.which("gh") or "gh",
        "issue",
        "list",
        "--repo",
        repo,
        "--state",
        "open",
        "--limit",
        "5000",
        "--json",
        "number",
    ]
    try:
        done = gh_app_run.run_gh(command, repo=repo, timeout=60)
        if done.returncode != 0:
            return None
        return {str(row["number"]) for row in json.loads(done.stdout)}
    except OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError:
        return None


def held_recently(work_root: pathlib.Path, issue: str, now: float | None = None) -> bool:
    """Whether a worktree of ``issue`` was touched in the last two hours."""
    moment = time.time() if now is None else now
    for folder in work_root.glob(f"{issue}-*"):
        try:
            if moment - folder.stat().st_mtime < _HELD_SECONDS:
                return True
        except OSError:
            return True
    return False


@contextlib.contextmanager
def _only_sweeper() -> Iterator[bool]:
    """Whether this loop may sweep now; False while another loop on the machine does."""
    path = forms.workspace_sweep_lock_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True  # closing the file frees the lock, also when the loop dies


class WorkspaceRound:
    """Each round remove closed issues' worktrees; once a night run the full sweep."""

    def __init__(
        self,
        work_root: pathlib.Path,
        open_now: Callable[[], set[str] | None],
        emit: Callable[[str, dict[str, object]], None],
    ) -> None:
        """Bind the round to the work folder, the open-issue source and the trace."""
        self.work_root = work_root
        self._open_now = open_now
        self._emit = emit
        self._swept_on: str | None = None
        #: Workspaces whose keep step failed, so a later round does not repeat it (issue #1865).
        self._tried: dict[str, tuple[int, int]] = {}

    def __call__(self, now: datetime | None = None) -> int:
        """Remove closed issues' worktrees; return how many went, 0 while another loop sweeps."""
        moment = now or datetime.now(UTC)
        still_open = self._open_now()
        if still_open is None:
            return 0
        with _only_sweeper() as mine:
            return self._sweep(moment, still_open) if mine else 0

    def _sweep(self, moment: datetime, still_open: set[str]) -> int:
        """Remove the closed issues' worktrees that are there now; the caller holds the lock."""
        ports = SweepPorts(
            git=run_git,
            closed=lambda issue: issue not in still_open,
            running=lambda issue: held_recently(self.work_root, issue, moment.timestamp()),
            emit=self._emit,
            now=lambda: moment,
            tried=self._tried,
        )
        sweep = WorkspaceSweep(self.work_root, ports)
        night = moment.astimezone().strftime("%Y-%m-%d")
        if moment.astimezone().hour in _NIGHT_HOURS and self._swept_on != night:
            self._swept_on = night
            return sweep.sweep()[0]
        closed = {issue_of(f) for f in self.work_root.glob("*-*")} - still_open - {None}
        return sum(sweep.remove_issue(issue) for issue in sorted(i for i in closed if i))


def sweeping[R](
    step: Callable[[], R], repo: str, emit: Callable[[str, dict[str, object]], None]
) -> Callable[[], R]:
    """The loop's merge step, followed by removing closed issues' worktrees, best-effort."""
    workspace_round = WorkspaceRound(forms.work_dir() / "devorg", lambda: open_issues(repo), emit)

    def run() -> R:
        result = step()
        try:
            workspace_round()
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            emit("work.sweep_failed", {"error": str(error)})
        sweep_shared_tmp(emit)
        emit(file_slots.TMP_SLOTS_EVENT, file_slots.slots_payload())  # issue #4644
        return result

    return run


def sweep_shared_tmp(emit: Callable[[str, dict[str, object]], None], root: pathlib.Path | None = None) -> int:
    """Remove test runs older than three hours from the shared /tmp; emit ``tmp.swept`` (issue #3437).

    The loop's start-up sweep ran once, while a loop runs for days; each round now
    clears what parallel deliveries left behind. Return how many folders went.
    """
    swept = sweep_old_pytest_runs(root)
    if swept.removed or swept.failed:
        tmp_root = str(root) if root is not None else tempfile.gettempdir()
        emit(TMP_SWEPT_EVENT, {**_swept_payload(swept), "tmp_root": tmp_root})
    return swept.removed


def _swept_payload(swept: PytestSweep) -> dict[str, object]:
    """The counts of one sweep, and each folder that stayed with its reason (issue #4888)."""
    failed = [{"path": path, "reason": reason} for path, reason in swept.failed]
    return {
        "removed": swept.removed,
        "garbage": swept.garbage,
        "freed_bytes": swept.freed_bytes,
        "slot_removed": swept.slot_removed,  # issue #4955: went because /tmp ran short of file slots
        "freed_slots": swept.freed_slots,
        "failed": failed,
    }


__all__ = ["WorkspaceRound", "held_recently", "open_issues", "sweep_shared_tmp", "sweeping"]
