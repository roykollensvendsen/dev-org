"""The loop removes closed issues' worktrees each round and sweeps once a night (issue #1788).

The sweep in ``dev_org.core.delivery.workspace`` knows only plain callables;
this module wires them for the running loop: git through ``subprocess``, the
open issues from ``gh``, and "running" as a worktree touched in the last two
hours. When the open issues cannot be read, nothing counts as closed, so a
failing ``gh`` never removes a live worktree.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from dev_org import gh_auth
from dev_org.core.delivery.workspace import SweepPorts, WorkspaceSweep, issue_of
from dev_org.gateway import github_dir
from dev_org.state import forms

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

#: A worktree touched this recently is held by a running delivery.
_HELD_SECONDS: Final = 2 * 3600
#: The local hours in which the night's full sweep may run.
_NIGHT_HOURS: Final = range(1, 6)


def _git(folder: pathlib.Path, args: tuple[str, ...]) -> tuple[int, str]:
    done = github_dir._git(["-C", str(folder), *args], cwd=None)
    return done.returncode, done.stdout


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
        done = gh_auth.run_gh(command, repo=repo, timeout=60)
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
        """Remove closed issues' worktrees; return how many went."""
        moment = now or datetime.now(UTC)
        still_open = self._open_now()
        if still_open is None:
            return 0
        ports = SweepPorts(
            git=_git,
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
        return result

    return run


__all__ = ["WorkspaceRound", "held_recently", "open_issues", "sweeping"]
