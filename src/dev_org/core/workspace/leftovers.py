"""Leftover delivery branches, worktrees and engine processes (t-GH-255, issue #1807).

The loop's start-up clean-up asks these functions what a past delivery left
behind and removes it. They read git, ``/proc`` and ``ps`` themselves; a GitHub
call is passed in by the caller (ADR-DEV-012), and so is the name of the owner
mark an engine adapter puts in each engine's environment, so this module knows
no gateway or engine.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
from typing import TYPE_CHECKING

from dev_org.core import keep
from dev_org.core.branches import is_delivery_branch
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

#: Where the kernel shows every process. A test points this at a made-up tree.
PROC = pathlib.Path("/proc")


def delivery_branches(repo: str) -> list[str]:
    """Every delivery branch in the local clone (GIT-E8), or [] on failure.

    Only branches dev-org itself would have named are listed (GIT-R2): a
    reused generation-1 form (``devorg-t-GH-<n>-fix``) or a person's branch
    is not dev-org's, so the clean-up never touches it.
    """
    git = shutil.which("git")
    if git is None:
        return []
    try:
        probe = subprocess.run(  # noqa: S603 - git with our own arguments
            [git, "-C", repo, "branch", "--list", "devorg/*"],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except OSError:
        return []
    return [line.strip() for line in probe.stdout.splitlines() if is_delivery_branch(line.strip())]


def branch_issue_number(branch: str) -> str:
    """The bare issue number a delivery branch names, or "" when it names none.

    Reads ``devorg/<n>-<slug>`` and the generation-1 ``devorg-t-GH-<n>-fix``
    form alike, so the board can tell whether an issue already has an open PR
    whichever of dev-org's own branch shapes carries it. A person's branch, or
    a branch that is not dev-org's, yields "" so it never claims an issue.
    """
    text = str(branch or "")
    if text.startswith("devorg-t-GH-"):
        return text[len("devorg-t-GH-") :].split("-", 1)[0]
    if text.startswith("devorg/"):
        return text[len("devorg/") :].split("-", 1)[0]
    return ""


def branch_has_pr(branch: str, *, repo: str, run_gh: Callable[[Sequence[str]], str]) -> bool:
    """Whether a delivery branch has an open PR; True when gh is unavailable.

    ``run_gh`` runs one ``gh`` command (its absolute path first) and returns
    what it printed; the caller decides whose token it carries.
    """
    gh = shutil.which("gh")
    if gh is None:
        return True  # no way to check: do not discard anything
    listed = run_gh([gh, "pr", "list", "-R", repo, "--head", branch, "--json", "number"]).strip()
    return bool(listed and listed != "[]")


def discard_branch(repo: str, branch: str) -> None:
    """Delete a delivery branch locally; best-effort."""
    git = shutil.which("git")
    if git is None:
        return
    try:
        subprocess.run(  # noqa: S603 - git with our own arguments
            [git, "-C", repo, "branch", "-D", branch],
            capture_output=True,
            check=False,
            timeout=30,
        )
    except OSError:
        return


def worktree_list(repo: str) -> list[tuple[str, str]]:
    """Every ``(path, branch)`` worktree in the clone, or [] on failure."""
    git = shutil.which("git")
    if git is None:
        return []
    try:
        probe = subprocess.run(  # noqa: S603 - git with our own arguments
            [git, "-C", repo, "worktree", "list", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except OSError:
        return []
    out: list[tuple[str, str]] = []
    path, branch = "", ""
    for line in probe.stdout.splitlines():
        if line.startswith("worktree "):
            if path:
                out.append((path, branch))
            path = line.split(" ", 1)[1]
            branch = ""
        elif line.startswith("branch "):
            branch = line.split(" ", 1)[1].replace("refs/heads/", "")
    if path:
        out.append((path, branch))
    return out


def worktree_live(path: str) -> bool:
    """Whether a worktree path is the cwd of any running process."""
    for entry in PROC.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cwd = entry.joinpath("cwd").resolve()
        except OSError:
            continue
        if str(cwd) == path:
            return True
    return False


def remove_worktree(repo: str, path: str) -> None:
    """Remove a git worktree, keeping its folder aside first (best-effort).

    The worktree folder dev-org is about to remove is moved whole under the
    state keep tree (t-GH-873), so a clean-up can never lose the working copy
    for good; git's registration is then pruned. A folder that cannot be kept
    is left where it is, never force-removed. Best-effort and idempotent.
    """
    git = shutil.which("git")
    worktree = pathlib.Path(path)
    state = forms.state_dir()
    if git is not None and worktree.is_dir():
        try:
            keep.move_folder_aside(worktree, state)
            subprocess.run(  # noqa: S603 - git with our own arguments
                [git, "-C", repo, "worktree", "prune"],
                capture_output=True,
                check=False,
                timeout=30,
            )
            keep.purge_expired(state)
        except OSError:
            return


def engine_owner(process_id: str, owner_env: str) -> str | None:
    """Who started an engine process: its live starter, "" when that is gone, None when unmarked.

    The answer comes from the owner mark (the variable ``owner_env``) the
    adapter puts in the environment of every engine it starts. No mark means
    somebody else started the process, and so does an environment that cannot
    be read: what cannot be proven ours is not ours to stop.
    """
    try:
        environment = (PROC / process_id / "environ").read_bytes()
    except OSError:
        return None
    for entry in environment.split(b"\0"):
        name, _, value = entry.partition(b"=")
        if name == owner_env.encode():
            starter = value.decode(errors="replace")
            alive = starter.isdigit() and (PROC / starter).exists()
            return starter if alive else ""
    return None


def engine_processes(owner_env: str) -> list[tuple[str, str]]:
    """Every engine process this program started, with its starter while that lives.

    An engine without the owner mark is left out, so the clean-up never sees
    it. An engine whose starter is gone comes back with an empty owner, which
    is what makes it a leftover. [] when ``ps`` cannot be run.
    """
    ps = shutil.which("ps")
    if ps is None:
        return []
    try:
        probe = subprocess.run(  # noqa: S603 - ps with our own arguments
            [ps, "-eo", "pid=,args="],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except OSError:
        return []
    found: list[tuple[str, str]] = []
    for line in probe.stdout.splitlines():
        if "opencode acp" in line or "opencode serve" in line:
            parts = line.strip().split(None, 1)
            if not parts:
                continue
            owner = engine_owner(parts[0], owner_env)
            # RULE: the clean-up stops only an engine this program started
            if owner is not None:
                found.append((parts[0], owner))
    return found


def kill_process(process_id: str) -> None:
    """Stop an engine process; best-effort."""
    try:
        os.kill(int(process_id), 9)
    except OSError, ValueError:
        return
