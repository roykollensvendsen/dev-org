"""How a rebase conflict ends an attempt, and what the next one is told (DEL-R25).

dev-org never resolves a conflict itself: it undoes its rebase and ends the
attempt ``FAILED`` with the reason ``conflict``. The message names the files
that conflict, so the next attempt's brief can say which ones to look at.
"""

from __future__ import annotations

import re

#: The reason code a conflict end carries, which the loop reads and counts.
REASON = "conflict"

#: Git's line for one conflicting file during a rebase.
_CONFLICT_LINE = re.compile(r"^CONFLICT \([^)]*\): .*?(?:Merge conflict in |in )(\S+)\s*$")

#: The most of git's other output a message keeps after the file names.
_TAIL = 200


def files_in(output: str) -> list[str]:
    """The conflicting files named in a rebase's output, in order, each once."""
    found: list[str] = []
    for line in output.splitlines():
        match = _CONFLICT_LINE.match(line.strip())
        if match and match.group(1) not in found:
            found.append(match.group(1))
    return found


def detail(stdout: str, stderr: str) -> str:
    """The detail a failed rebase reports: its conflicting files, then git's tail.

    Git prints the ``CONFLICT`` lines on standard output and its hint on
    standard error; cutting only the error's tail lost the file names.
    """
    files = files_in(f"{stdout}\n{stderr}")
    tail = stderr.strip()[-_TAIL:]
    if files:
        return f"conflicting files: {', '.join(files)}" + (f"; {tail}" if tail else "")
    return tail or REASON


def message(branch: str, found: str) -> str:
    """The failed attempt's message; the rebase has already been undone."""
    return (
        f"rebase of {branch} onto main conflicted; dev-org undid its rebase and "
        f"never resolves a conflict itself: {found}"
    )
