"""Keep main's side of a conflict that only a mend wrote on main (issue #4243).

When main breaks, a mend repairs it while a running delivery may fix the same
lines in its own branch. The second fix to merge then conflicts in a
hand-written file. When every commit main gained on that file since the branch
forked names a "Main is red" issue in its ``Issue:`` trailer, the conflict
needs no judgement: main already has the fix, so the conflicting hunks take
main's side and the branch's other changes to the file stay.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Callable

    #: Answers whether an issue number names a mend ("Main is red") issue.
    IsMend = Callable[[str], bool]
    #: Runs one git command in a checkout folder.
    Git = Callable[..., subprocess.CompletedProcess[str]]

_ISSUE_TRAILER = re.compile(r"^Issue:\s*(?:GH-|#)?(\d+)\s*$", re.MULTILINE)
_COMMIT_END = "\x1e"


def keep_mend_sides(git: Git, folder: str, paths: set[str], since: str, is_mend: IsMend) -> list[str] | None:
    """Resolve each path with main's side of its hunks when only mends changed it; the hunks, or None.

    ``since`` is the range of main's commits since the branch forked. None
    means some path was changed on main by a commit that is not a mend, and
    nothing was touched.
    """
    if not all(_only_mends_changed(git, folder, path, since, is_mend) for path in sorted(paths)):
        return None
    hunks: list[str] = []
    for path in sorted(paths):
        hunks.extend(_take_main_hunks(git, folder, path))
    return hunks


def _only_mends_changed(git: Git, folder: str, path: str, since: str, is_mend: IsMend) -> bool:
    """True when main changed ``path`` in ``since``, and every such commit names a mend issue."""
    listed = git(folder, "log", f"--format=%B{_COMMIT_END}", since, "--", path)
    messages = [text for text in listed.stdout.split(_COMMIT_END) if text.strip()]
    return bool(messages) and all(_names_mend(message, is_mend) for message in messages)


def _names_mend(message: str, is_mend: IsMend) -> bool:
    """True when the commit message's ``Issue:`` trailer names a mend issue."""
    numbers = _ISSUE_TRAILER.findall(message)
    return bool(numbers) and all(is_mend(number) for number in numbers)


def _take_main_hunks(git: Git, folder: str, path: str) -> list[str]:
    """Write ``path`` with main's side of every conflicting hunk, stage it, and name the hunks."""
    root = Path(folder)
    sides = [root / ".git" / f"mend-side-{stage}" for stage in ("2", "1", "3")]
    for stage, side in zip(("2", "1", "3"), sides, strict=True):
        side.write_text(git(folder, "show", f":{stage}:{path}").stdout, encoding="utf-8")
    names = [str(side) for side in sides]
    marked = git(folder, "merge-file", "-p", *names).stdout
    kept = git(folder, "merge-file", "-p", "--ours", *names).stdout
    for side in sides:
        side.unlink()
    (root / path).write_text(kept, encoding="utf-8")
    git(folder, "add", "--", path)
    return [f"{path}:{start}-{end}" for start, end in main_hunk_lines(marked)]


def main_hunk_lines(marked: str) -> list[tuple[int, int]]:
    """The line ranges main's side of each conflict takes in the file resolved to main's side."""
    ranges: list[tuple[int, int]] = []
    line = 0
    side = "both"
    start = 0
    for text in marked.splitlines():
        if text.startswith("<<<<<<<"):
            side, start = "main", line + 1
        elif text.startswith("=======") and side == "main":
            side = "branch"
            ranges.append((start, max(start, line)))
        elif text.startswith(">>>>>>>") and side == "branch":
            side = "both"
        elif side != "branch":
            line += 1
    return ranges
