"""The engine's one turn at its own branch's rebase conflict (issue #1075).

When a delivery's branch conflicts as dev-org rebases it onto main after the
engine's work, dev-org does not resolve the conflict itself (DEL-R25). It
hands the engine one turn in the conflicted working tree, naming the
conflicted files and the rule to keep the intent of both sides. Afterwards
dev-org checks the result: the rebase finished, the branch sits on main, and
no conflict marker is left in the named files. Anything else undoes the
rebase, so the branch holds the engine's committed work as before, and the
delivery stops as it did before this turn existed.
"""

from __future__ import annotations

import pathlib
from typing import TYPE_CHECKING

from dev_org.model.results.conflict_end import conflicting_files

if TYPE_CHECKING:
    from collections.abc import Callable

#: The lines git writes around each side of a conflict it could not merge.
_MARKERS = ("<<<<<<< ", ">>>>>>> ")


def handback_mandate(files: tuple[str, ...], *, base: str) -> str:
    """The engine's brief for the turn: the conflicted files and the rule to keep both sides."""
    named = "\n".join(f"- {name}" for name in files) or "- (git names them in `git status`)"
    return (
        f"A rebase of this branch onto {base} stopped on conflicts. Main changed "
        "the same lines as this branch's own commits. Resolve every conflict so "
        "the result keeps the intent of both sides: what main changed and what "
        "this branch added. Remove every conflict marker, `git add` each "
        "resolved file, and run `GIT_EDITOR=true git rebase --continue` until "
        "the rebase finishes. Do not abort the rebase, skip a commit, or change "
        f"anything else. The conflicted files:\n{named}"
    )


def rebase_in_progress(git: Callable[..., str], cwd: pathlib.Path) -> bool:
    """Whether a rebase is still stopped in the working tree at ``cwd``."""
    for state in ("rebase-merge", "rebase-apply"):
        path = pathlib.Path(git("rev-parse", "--git-path", state).strip())
        if (path if path.is_absolute() else cwd / path).exists():
            return True
    return False


def files_with_markers(cwd: pathlib.Path, files: tuple[str, ...]) -> tuple[str, ...]:
    """The named files that still hold a conflict marker at the start of a line."""
    left: list[str] = []
    for name in files:
        path = cwd / name
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if any(line.startswith(_MARKERS) for line in text.splitlines()):
            left.append(name)
    return tuple(left)


def resolve_by_engine(
    git: Callable[..., str],
    *,
    cwd: pathlib.Path,
    base: str,
    turn: Callable[[str, tuple[str, ...]], None],
) -> str:
    """Give the engine one turn at a stopped rebase; ``""`` when resolved, else why not.

    ``turn`` runs the engine with the brief and the conflicted files; it must
    not raise for an engine that fails, since the check after it decides.
    When the turn did not finish the rebase cleanly, the rebase is undone
    (aborted, or the branch reset to its head before the rebase) and the
    returned text names what was left.
    """
    files = conflicting_files(git)
    before = git("rev-parse", "ORIG_HEAD").strip()
    turn(handback_mandate(files, base=base), files)
    listed = ", ".join(files) or "conflict"
    if rebase_in_progress(git, cwd):
        git("rebase", "--abort")
        return f"{listed} (the engine's turn left the rebase unfinished)"
    left = files_with_markers(cwd, files)
    on_base = git("merge-base", base, "HEAD").strip() == git("rev-parse", base).strip()
    if left or not on_base:
        git("reset", "--hard", before)
        why = f"conflict markers remain in {', '.join(left)}" if left else "the branch is not on main"
        return f"{listed} (after the engine's turn {why})"
    return ""


__all__ = ["files_with_markers", "handback_mandate", "rebase_in_progress", "resolve_by_engine"]
