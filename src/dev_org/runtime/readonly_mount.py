"""Run one command with given folders mounted read-only (issue #5084, DEL-R38).

A test must never write in dev-org's two folders, the settings folder and the
state folder. A child process that is not Python, such as ``git`` or a shell
script, was caught only afterwards, by comparing the folders before and after.
This helper runs a command under ``bwrap`` with those folders mounted
read-only, so a write fails at once and the result names the command.

It isolates the folders it is given and nothing else: the rest of the
machine is mounted as it is, writable where it was writable (DEL-R31).
A folder that does not exist is not mounted.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

#: What the helper says when it cannot build the sandbox at all.
NOT_AVAILABLE = "mount sandbox not available: bwrap is not installed"


@dataclass(frozen=True)
class ReadonlyRun:
    """What happened to one command run with its folders read-only.

    ``available`` is false when ``bwrap`` is missing and nothing ran;
    ``returncode`` is then ``None``. ``message`` says in one line what
    happened, naming the command and the read-only folders.
    """

    available: bool
    returncode: int | None
    stdout: str
    stderr: str
    message: str

    @property
    def ok(self) -> bool:
        """True when the command ran and ended with status 0."""
        return self.returncode == 0


def _bwrap_args(bwrap: str, folders: Sequence[Path]) -> list[str]:
    """The ``bwrap`` words that keep the machine as it is but ``folders`` read-only."""
    args = [bwrap, "--dev-bind", "/", "/"]
    for folder in folders:
        args += ["--ro-bind-try", str(folder), str(folder)]
    return args


def _named_folders(folders: Sequence[Path], stderr: str) -> str:
    """The folders the error output names, or all of them when it names none."""
    hit = [str(folder) for folder in folders if str(folder) in stderr]
    return ", ".join(hit or [str(folder) for folder in folders]) or "no folders"


def _message(command: Sequence[str], folders: Sequence[Path], done: subprocess.CompletedProcess[str]) -> str:
    """One line naming the command, its status and the folders it could not write."""
    shown = shlex.join(command)
    named = _named_folders(folders, done.stderr)
    if done.returncode == 0:
        return f"{shown} ran with {named} read-only"
    return f"{shown} failed with status {done.returncode} while {named} was read-only"


def run_readonly(
    command: Sequence[str],
    folders: Sequence[Path],
    *,
    timeout: float | None = None,
) -> ReadonlyRun:
    """Run ``command`` with every folder in ``folders`` mounted read-only.

    When ``bwrap`` is not on ``PATH``, nothing runs and the result says the
    sandbox is not available; the helper never raises for that.
    """
    bwrap = shutil.which("bwrap", path=os.environ.get("PATH", ""))
    if bwrap is None:
        return ReadonlyRun(available=False, returncode=None, stdout="", stderr="", message=NOT_AVAILABLE)
    args = [*_bwrap_args(bwrap, folders), "--", *command]
    done = subprocess.run(  # noqa: S603 - bwrap and the caller's own list, never a shell line
        args,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )
    return ReadonlyRun(
        available=True,
        returncode=done.returncode,
        stdout=done.stdout,
        stderr=done.stderr,
        message=_message(command, folders, done),
    )
