"""Carry a pull request cut before the folder move across it, before its conflict goes back (issue #6679).

The move of ADR-DEV-047 rewrote every import line, so a pull request branched
before it conflicts on each import it edits. ``scripts/carry_across_move.py``
replays such a branch through the move's own rename table. This step runs it
in the checkout the loop started from, pushes a clean carry with a lease, and
writes its own event, so the pull request is not counted as a conflict.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.generation.build.runner import ProgramRun, run_program

if TYPE_CHECKING:
    from collections.abc import Callable

    Sink = Callable[[str, dict[str, object]], None]

#: The script that carries a branch, relative to the repository's root.
CARRY_SCRIPT = Path("scripts") / "carry_across_move.py"
#: The trace event of a clean carry.
CARRIED_EVENT = "merge.folder_move_carried"
#: What the script prints first when the branch came across with no conflict.
CARRIED = "carried cleanly"
#: How long one carry may take, in seconds.
CARRY_TIMEOUT = 600


def _run(args: list[str], root: Path) -> ProgramRun | None:
    """Run one program in ``root``; None when it could not be started or ran too long."""
    try:
        return run_program(args, cwd=root, timeout=CARRY_TIMEOUT)
    except OSError, subprocess.TimeoutExpired:
        return None


def head_branch(pr: str, github: object) -> str:
    """The head branch of pull request ``pr`` as GitHub reports it, or an empty text when unknown."""
    read = getattr(github, "pr_head", None)
    head = read(pr=pr) if callable(read) else {}
    return str(head.get("branch") or "") if isinstance(head, dict) else ""


def carry_pr(pr: str, branch: str, root: Path, on_event: Sink) -> bool:
    """Carry pull request ``pr`` across the move when it was cut before it; whether it came across."""
    if not branch or not (root / CARRY_SCRIPT).is_file():
        return False
    fetched = _run(["git", "fetch", "-q", "origin", "main", branch], root)
    if fetched is None or fetched.exit_code != 0:
        return False
    script = [sys.executable, str(CARRY_SCRIPT), f"origin/{branch}", "--onto", "origin/main"]
    done = _run([*script, "--push", f"origin:{branch}"], root)
    if done is None or done.exit_code != 0 or not done.stdout.startswith(CARRIED):
        return False
    on_event(CARRIED_EVENT, {"pr": pr, "branch": branch, "head": done.stdout.split()[-1]})
    return True


def carrying_first(
    hand_on: Callable[[str], str], board: Callable[[], object], root: Path, on_event: Sink
) -> Callable[[str], str]:
    """``hand_on``, tried only after a carry across the folder move did not bring the PR across."""

    def step(pr: str) -> str:
        if carry_pr(pr, head_branch(pr, board()), root, on_event):
            return "the folder move carry"
        return hand_on(pr)

    return step
