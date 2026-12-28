"""Run one plain git command in a folder and hand back its exit code and output.

For a caller that needs git itself and no GitHub adapter (issue #3382). The
module imports nothing from dev-org, so every layer may use it.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Sequence

#: How long one git or gh command may run before it is stopped (DEL-R51).
GIT_TIMEOUT_SECONDS: Final = 120


class GitTimeoutError(RuntimeError):
    """Git ran past its time limit: a ``RuntimeError`` a caller may tell apart from a missing git."""


def run_git(folder: pathlib.Path, args: Sequence[str]) -> tuple[int, str]:
    """Git's exit code and standard output for ``args`` run in ``folder``.

    A failed command is an answer, not an error: the caller reads the code.
    Raises ``RuntimeError`` when git is missing or runs too long.
    """
    git = shutil.which("git")
    if not git:
        msg = "git is not installed"
        raise RuntimeError(msg)
    try:
        done = subprocess.run(  # noqa: S603 - git with our own arguments
            [git, "-C", str(folder), *args],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise GitTimeoutError(_limit_message(error)) from error
    return done.returncode, done.stdout


def timed_out_as_failure(error: subprocess.TimeoutExpired) -> subprocess.CalledProcessError:
    """A git call that ran past its limit, as the failure a ``check=True`` call raises.

    A caller that already handles git failing then handles git hanging too,
    and never meets a bare ``TimeoutExpired``.
    """
    return subprocess.CalledProcessError(-1, error.cmd, error.output, _limit_message(error))


def _limit_message(error: subprocess.TimeoutExpired) -> str:
    """The words for a command that ran past its time limit."""
    command = error.cmd if isinstance(error.cmd, str) else " ".join(map(str, error.cmd))
    return f"`{command}` ran past its time limit of {error.timeout:g} s"


__all__ = ["GIT_TIMEOUT_SECONDS", "GitTimeoutError", "run_git", "timed_out_as_failure"]
