"""The checks-broken pause kept on disk, so ``dev-org start`` can lift it (issue #5601, DEL-R64).

The running loop writes the pause here when local checks fail the same way
for every issue, and reads at each look whether the file is gone. ``dev-org
start`` runs the failed check on a fresh copy of main, and removes the file
only when it passes (DEL-R9), so the loop resumes only on checks that work.
"""

from __future__ import annotations

import json
import shlex
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable

    #: Runs one command in a folder; a result with ``returncode`` 0 passed.
    Runner = Callable[..., subprocess.CompletedProcess[str]]

#: The file in the shared state folder that holds an open checks-broken pause.
PAUSE_FILE = "checks-paused.json"


class ChecksPauseFile:
    """The stored pause: written by the loop, read and removed by ``dev-org start``."""

    def __init__(self, checkout: Path | None = None, state_dir: Path | None = None) -> None:
        """Keep the checkout the checks ran in, and the folder the file lives in."""
        self._checkout = checkout
        self._state_dir = state_dir

    @property
    def path(self) -> Path:
        """Where the pause is kept."""
        return (self._state_dir or forms.state_dir()) / PAUSE_FILE

    def store(self, paused: dict[str, object] | None) -> None:
        """Keep ``paused`` with the checkout it came from, or remove the file when None."""
        if paused is None:
            self.path.unlink(missing_ok=True)
            return
        record = {**paused, "checkout": str(self._checkout) if self._checkout else ""}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(record, sort_keys=True, default=str) + "\n", encoding="utf-8")

    def read(self) -> dict[str, object] | None:
        """The open pause, or None when there is none or it cannot be read."""
        try:
            parsed = json.loads(self.path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None

    def lifted(self) -> bool:
        """Whether the pause has been lifted: the file is gone."""
        return not self.path.exists()


def failed_on_main(paused: dict[str, object], run: Runner | None = None) -> str | None:
    """Run the paused check on a fresh copy of main; the reason it failed, or None when it passed."""
    run = run or subprocess.run
    check, checkout = str(paused.get("check") or ""), str(paused.get("checkout") or "")
    if not check or not checkout:
        return None
    with tempfile.TemporaryDirectory(prefix="dev-org-main-checks-") as scratch:
        copy = str(Path(scratch) / "main")
        steps = (
            (["git", "fetch", "--quiet", "origin", "main"], checkout),
            (["git", "worktree", "add", "--detach", "--quiet", copy, "origin/main"], checkout),
        )
        for argv, where in steps:
            if run(argv, cwd=where, capture_output=True, text=True, check=False).returncode != 0:
                return f"could not take a copy of main: {' '.join(argv)}"
        try:
            done = run(shlex.split(check), cwd=copy, capture_output=True, text=True, check=False)
        finally:
            run(
                ["git", "worktree", "remove", "--force", copy], cwd=checkout, capture_output=True, check=False
            )
    return None if done.returncode == 0 else f"{check} still fails on main"


def lift_after_main_checks(pause: ChecksPauseFile, run: Runner | None = None) -> str | None:
    """Lift an open checks-broken pause when its check passes on main; why not, when it does not."""
    paused = pause.read()
    if paused is None:
        return None
    failure = failed_on_main(paused, run)
    if failure is not None:
        return failure
    pause.store(None)
    return None
