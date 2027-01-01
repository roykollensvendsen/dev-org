"""The commit a pull request's "before" is drawn from: where its head leaves main (issue #5714).

On 28.12 the likeness check held PR #4232, which changed only a test, because
main had changed two screens since the head was cut. "Before" is now the
merge base of the head and main, so main's own newer work never shows as the
pull request's change.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    #: Runs one command in a folder and raises when it fails, as the folder's ``Runner``.
    Runner = Callable[[Sequence[str], Path], None]

#: Run ``git`` with the arguments after the first, writing its output to the file named first.
_TO_FILE = 'out=$1; shift; git "$@" > "$out"'


def git_line(folder: Path, args: Sequence[str], out: Path, runner: Runner) -> str:
    """The first line ``git <args>`` prints in ``folder``; the runner keeps no output, so it goes by file."""
    runner(["sh", "-c", _TO_FILE, "sh", str(out), *args], folder)
    line = out.read_text(encoding="utf-8").strip().split("\n", 1)[0]
    if not line:
        msg = f"git {' '.join(args)} printed nothing"
        raise RuntimeError(msg)
    return line


def merge_base(folder: Path, refs: tuple[str, str], out: Path, runner: Runner) -> str:
    """The commit where the head of ``refs`` (main, head) leaves main, as a full hash."""
    return git_line(folder, ("merge-base", *refs), out, runner)
