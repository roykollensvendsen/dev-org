"""The loop's merge step, with main's quality measured after it in the background (issue #1791).

A full measurement takes about 40 seconds, so the Quality tab must never
measure while a person presses keys. After each merge pass this measures the
newest commit on ``origin/main`` once, in its own detached checkout in the
state folder, and keeps the document; a commit already kept costs one fetch.
At most one measurement runs at a time; a pass that finds one running starts
none.
"""

from __future__ import annotations

import subprocess
import threading
from typing import TYPE_CHECKING

from dev_org import cli_shell
from dev_org.commands import quality as command
from dev_org.core import quality
from dev_org.core.runner import _git as runner_git
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: The detached checkout of main the measurement reads, in the state folder.
CHECKOUT_DIR = "quality-checkout"


def measure_main(repo: Path, folder: Path | None = None) -> str:
    """Measure ``origin/main`` of ``repo`` once and keep its document; the commit measured.

    The commit is empty when main cannot be read. A commit already kept is
    not measured again.
    """
    runner_git(repo, "fetch", "-q", "origin", "main")
    commit = runner_git(repo, "rev-parse", "origin/main").strip()
    if not commit or quality.kept_document(command.documents_path(), commit) is not None:
        return commit
    place = forms.state_dir() / CHECKOUT_DIR if folder is None else folder
    if (place / ".git").exists():
        runner_git(place, "checkout", "-q", "--detach", commit)
    else:
        runner_git(repo, "worktree", "add", "-q", "--detach", str(place), commit)
    command.kept_or_measured(place)
    return commit


class MeasureAfterMerge:
    """A merge step that starts one background measurement of main after each pass."""

    def __init__(
        self,
        merge_step: Callable[[], object],
        repo: Path,
        emit: Callable[[str, dict[str, object]], None],
        measure: Callable[[Path], str] = measure_main,
    ) -> None:
        """Wrap ``merge_step``; ``measure`` measures main of ``repo`` and names its commit."""
        self._merge_step = merge_step
        self._repo = repo
        self._emit = emit
        self._measure = measure
        self._running = threading.Lock()
        self.thread: threading.Thread | None = None

    def __call__(self) -> object:
        """Run the merge pass, then start the measurement unless one is running."""
        result = self._merge_step()
        self.start()
        return result

    def start(self) -> bool:
        """Start one measurement in the background; False when one is already running."""
        if not self._running.acquire(blocking=False):
            return False
        self.thread = threading.Thread(target=self._run, name="quality-after-merge", daemon=True)
        self.thread.start()
        return True

    def _run(self) -> None:
        try:
            commit = self._measure(self._repo)
            self._emit("quality.kept", {"commit": commit})
        except (OSError, ValueError, subprocess.CalledProcessError, cli_shell.CliError) as error:
            self._emit("quality.failed", {"error": str(error)})
        finally:
            self._running.release()
