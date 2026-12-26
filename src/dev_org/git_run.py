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

#: How long one git command may run before it is stopped (DEL-R51).
_TIMEOUT_SECONDS: Final = 120


def run_git(
    folder: pathlib.Path, args: Sequence[str], *, timeout: float = _TIMEOUT_SECONDS
) -> tuple[int, str]:
    """Git's exit code and standard output for ``args`` run in ``folder``.

    A failed command is an answer, not an error: the caller reads the code.
    Raises ``RuntimeError`` when git is missing, and
    ``subprocess.TimeoutExpired`` when the command runs too long.
    """
    git = shutil.which("git")
    if not git:
        msg = "git is not installed"
        raise RuntimeError(msg)
    done = subprocess.run(  # noqa: S603 - git with our own arguments
        [git, "-C", str(folder), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return done.returncode, done.stdout


__all__ = ["run_git"]
