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

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable

    #: Runs one command in a folder; a result with ``returncode`` 0 passed.
    Runner = Callable[..., subprocess.CompletedProcess[str]]

#: The file in the shared state folder that holds an open checks-broken pause.
PAUSE_FILE = "checks-paused.json"

#: Seconds one git step may take before it counts as failed (DEL-R51).
GIT_LIMIT_S = 120

#: Seconds the check may run on main: a whole test suite takes minutes, a hung one never ends.
CHECK_LIMIT_S = 1800


class ChecksPauseFile:
    """The stored pause: written by the loop, read and removed by ``dev-org start``."""

    def __init__(self, checkout: Path | None = None, state_dir: Path | None = None) -> None:
        """Keep the checkout the checks ran in, and the folder the file lives in."""
        self._checkout = checkout
        self._state_dir = state_dir
        #: Whether this process wrote the open pause; a missing file means lifted only then.
        self._written = False

    @property
    def path(self) -> Path:
        """Where the pause is kept."""
        return (self._state_dir or forms.state_dir()) / PAUSE_FILE

    def store(self, paused: dict[str, object] | None) -> None:
        """Keep ``paused`` with the checkout it came from, or remove the file when None.

        A folder that cannot be written never raises into the loop: the loop
        stays paused, and its own wait ends the pause.
        """
        try:
            if paused is None:
                self.path.unlink(missing_ok=True)
                return
            self._written = False
            record = {**paused, "checkout": str(self._checkout) if self._checkout else ""}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(record, sort_keys=True, default=str) + "\n", encoding="utf-8")
            self._written = True
        except OSError:
            return

    def read(self) -> dict[str, object] | None:
        """The open pause, or None when there is none or it cannot be read."""
        try:
            parsed = json.loads(self.path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None

    def lifted(self) -> bool:
        """Whether the pause this process wrote has been lifted: its file is gone."""
        return self._written and not self.path.exists()


def _passes(run: Runner, argv: list[str], folder: str, limit_s: int) -> bool:
    """Whether a command ends well in ``folder`` within ``limit_s``; one that cannot start does not.

    The output is dropped, not captured: a process the command left behind
    would hold a captured pipe open long after the limit.
    """
    quiet = subprocess.DEVNULL
    try:
        done = run(argv, cwd=folder, stdout=quiet, stderr=quiet, check=False, timeout=limit_s)
    except OSError, subprocess.TimeoutExpired:
        return False
    return done.returncode == 0


def failed_on_main(paused: dict[str, object], run: Runner | None = None) -> str | None:
    """Run the paused check on a fresh copy of main; the reason it failed, or None when it passed."""
    run = run or subprocess.run
    check, checkout = str(paused.get("check") or ""), str(paused.get("checkout") or "")
    if not check or not checkout:
        return None
    with tempfile.TemporaryDirectory(prefix="dev-org-main-checks-") as scratch:
        copy = str(Path(scratch) / "main")
        steps = (
            ["git", "fetch", "--quiet", "origin", "main"],
            ["git", "worktree", "add", "--detach", "--quiet", copy, "origin/main"],
        )
        try:
            for argv in steps:
                if not _passes(run, argv, checkout, GIT_LIMIT_S):
                    return f"could not take a copy of main: {shlex.join(argv)}"
            passed = _passes(run, shlex.split(check), copy, CHECK_LIMIT_S)
        finally:
            _passes(run, ["git", "worktree", "remove", "--force", copy], checkout, GIT_LIMIT_S)
    return None if passed else f"{check} still fails on main"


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
