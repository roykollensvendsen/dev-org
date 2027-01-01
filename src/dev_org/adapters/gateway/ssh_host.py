"""Reach another machine over SSH: run a shell script there, copy a file there (issue #1433).

``dev-org deploy`` sets a hub up on a machine the owner logs into with an
SSH key. This adapter is the only place that knows how: it calls the local
``ssh`` and ``scp`` programs. A test hands it a fake runner and reads the
scripts and copies it was asked for, so no machine is needed.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from dev_org.foundation.support.gh_token import run_gh

if TYPE_CHECKING:
    import pathlib


@dataclass(frozen=True)
class Ran:
    """What one command on the host returned: its exit code and its output."""

    code: int
    out: str


class Runner(Protocol):
    """Run one local command (``ssh`` or ``scp``) and return what it did."""

    def __call__(self, argv: list[str]) -> Ran:
        """Run ``argv`` and return its exit code and output."""
        ...


#: SSH options for an unattended run: never ask for a password, give up soon.
SSH_OPTIONS: tuple[str, ...] = ("-o", "BatchMode=yes", "-o", "ConnectTimeout=15")
_TIMEOUT_S = 1800.0


def local_runner(argv: list[str]) -> Ran:
    """Run a local ``ssh`` or ``scp`` command for real."""
    # The gateway's own process call: it captures text, never raises on the
    # exit code, and keeps this adapter off the core's runner (issue #1993).
    done = run_gh(argv, timeout=_TIMEOUT_S)
    return Ran(done.returncode, (done.stdout + done.stderr).strip())


class SshHost:
    """One machine reached by ``ssh <host>``; the host is an SSH name or ``user@address``."""

    def __init__(self, host: str, runner: Runner = local_runner) -> None:
        """Hold the host's SSH name and the runner that calls ``ssh``."""
        self.host = host
        self._run = runner

    def script(self, text: str) -> Ran:
        """Run ``text`` as a POSIX shell script on the host, stopping at its first failure."""
        return self._run(["ssh", *SSH_OPTIONS, self.host, f"sh -ec {shlex.quote(text)}"])

    def copy(self, local: pathlib.Path, remote: str, *, mode: str = "600") -> Ran:
        """Copy one local file to ``remote`` (a path relative to the host's home), then set its mode."""
        sent = self._run(["scp", "-q", *SSH_OPTIONS, str(local), f"{self.host}:{remote}"])
        if sent.code != 0:
            return sent
        return self.script(f"chmod {mode} {shlex.quote(remote)}\n")
