"""List, discard and remove leftover delivery worktrees, branches and engines (slice S7).

The loop's start-up clean-up asks these helpers what a past delivery left
behind and removes it. They moved here from the service so that one owner
holds the worktree and branch job (ADR-DEV-036). They use only the state
layer and the small shared core modules: anything that needs an adapter (the
GitHub pull request list, the engine owner mark) is handed in by the caller.
"""

from __future__ import annotations

import contextlib
import logging
import os
import pathlib
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.board.loop import keep
from dev_org.core.delivery.workspace.workspace.git_limit import GIT_TIMEOUT
from dev_org.core.delivery.workspace.workspace.left_alone import LeftAloneMemory
from dev_org.foundation.state import forms
from dev_org.foundation.state.created_things import LOCAL_BRANCH, REMOTE_BRANCH, WORKING_COPY, CreatedThings
from dev_org.model.names.branches import is_delivery_branch, issue_number_from_branch

if TYPE_CHECKING:
    from collections.abc import Callable

_LOG = logging.getLogger(__name__)

#: Where the kernel shows every process. A test points this at a made-up tree.
_PROC = pathlib.Path("/proc")

#: Set by pytest while a test runs; its presence is how clean-up knows it is under a test.
_UNDER_TEST_ENV = "PYTEST_CURRENT_TEST"


def outside_test_state(path: pathlib.Path) -> bool:
    """Whether a test is running and the path lies outside its temporary state folder (DEL-R38).

    Under a test dev-org's folders are temporary ones, so a worktree to remove
    must lie inside the state folder the test set up. A wrongly set-up test
    (say a ``DEVORG_WORKTREES_ROOT`` left pointing at the operator's work
    folder) is then refused instead of moving a live working copy away.
    Outside a test this is always False and removal works as before.
    """
    if _UNDER_TEST_ENV not in os.environ:
        return False
    try:
        return not path.resolve().is_relative_to(forms.state_dir().resolve())
    except OSError, RuntimeError:
        return True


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
            [git, "-C", repo, "branch", "--list", "--format=%(refname:short)", "devorg/*"],
            capture_output=True,
            text=True,
            check=False,
            timeout=GIT_TIMEOUT,
        )
    except OSError, subprocess.TimeoutExpired:
        return []
    return [line.strip() for line in probe.stdout.splitlines() if is_delivery_branch(line.strip())]


def owns_remote_branch(branch: str) -> bool:
    """Whether dev-org's own record says it pushed ``branch`` first (GIT-R2, DEL-R10).

    A branch of the same name that a person's session pushed has no such
    line, so dev-org never pushes to it and never removes it.
    """
    issue = issue_number_from_branch(branch) or ""
    return CreatedThings(forms.state_dir()).owns(REMOTE_BRANCH, issue, branch)


def branch_has_pr(branch: str, list_prs: Callable[[str], str | None]) -> bool:
    """Whether a delivery branch has an open PR; True when the list cannot be read.

    ``list_prs`` returns the JSON list of open pull requests whose head is the
    branch, or None when there is no way to ask (then nothing is discarded).
    """
    listed = list_prs(branch)
    if listed is None:
        return True  # no way to check: do not discard anything
    return bool(listed.strip() and listed.strip() != "[]")


def discard_branch(repo: str, branch: str) -> bool:
    """Delete a delivery branch locally; best-effort. True only when git deleted it."""
    git = shutil.which("git")
    if git is None:
        return False
    try:
        done = subprocess.run(  # noqa: S603 - git with our own arguments
            [git, "-C", repo, "branch", "-D", branch],
            capture_output=True,
            check=False,
            timeout=GIT_TIMEOUT,
        )
    except OSError, subprocess.TimeoutExpired:
        return False
    return done.returncode == 0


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
            timeout=GIT_TIMEOUT,
        )
    except OSError, subprocess.TimeoutExpired:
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
    for entry in _PROC.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cwd = entry.joinpath("cwd").resolve()
        except OSError:
            continue
        if str(cwd) == path:
            return True
    return False


def remove_worktree(repo: str, path: str) -> bool:
    """Remove a git worktree, keeping its folder aside first (best-effort).

    The worktree folder dev-org is about to remove is moved whole under the
    state keep tree (t-GH-873), so a clean-up can never lose the working copy
    for good; git's registration is then pruned. A folder that cannot be kept
    is left where it is, never force-removed. Only a folder inside dev-org's
    own work folder, its legacy worktrees folder or a ``DEVORG_WORKTREES_ROOT``
    override is ever moved (DEL-R38); any other folder is somebody else's
    working copy and is left where it is with a warning that names it.
    While a test runs, a folder outside the test's state folder is refused too.
    Best-effort and idempotent. True only when the folder was moved aside.
    """
    git = shutil.which("git")
    worktree = pathlib.Path(path)
    state = forms.state_dir()
    if not forms.is_delivery_worktree(worktree):
        _LOG.warning(
            "refusing to move worktree folder %s: it lies outside dev-org's "
            "work folder, legacy worktrees folder and DEVORG_WORKTREES_ROOT (DEL-R38)",
            worktree,
        )
        return False
    if outside_test_state(worktree):
        _LOG.error(
            "refusing to move worktree folder %s: a test is running and it lies "
            "outside the test's temporary state folder %s (DEL-R38)",
            worktree,
            state,
        )
        return False
    if git is None or not worktree.is_dir():
        return False
    try:
        keep.move_folder_aside(worktree, state)
    except OSError:
        return False
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run(  # noqa: S603 - git with our own arguments
            [git, "-C", repo, "worktree", "prune"],
            capture_output=True,
            check=False,
            timeout=GIT_TIMEOUT,
        )
        keep.purge_expired(state)
    return True


def remove_file(path: str | pathlib.Path) -> bool:
    """Remove one file dev-org keeps, only when it lies inside the two folders (DEL-R38).

    The housekeeping that removes stop markers, leases and stale state files
    calls this before each removal. A path outside the state and config folders
    of DEL-R28 is left in place with one error line that names it. Returns True
    only when the file was removed.
    """
    target = pathlib.Path(path)
    if not forms.is_inside_dev_org_folders(target):
        _LOG.error(
            "refusing to remove %s: it lies outside dev-org's state and config folders (DEL-R38)",
            target,
        )
        return False
    try:
        target.unlink(missing_ok=True)
    except OSError:
        return False
    return True


def engine_owner(process_id: str, owner_env: str) -> str | None:
    """Who started an engine process: its live starter, "" when that is gone, None when unmarked.

    The answer comes from the owner mark (the environment variable named
    ``owner_env``) the adapter puts in the environment of every engine it
    starts. No mark means somebody else started the process, and so does an
    environment that cannot be read: what cannot be proven ours is not ours to stop.
    """
    try:
        environment = (_PROC / process_id / "environ").read_bytes()
    except OSError:
        return None
    for entry in environment.split(b"\0"):
        name, _, value = entry.partition(b"=")
        if name == owner_env.encode():
            starter = value.decode(errors="replace")
            alive = starter.isdigit() and (_PROC / starter).exists()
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


@dataclass
class CleanupAccount:
    """What one clean-up removed, and what it found but kept with the reason (DEL-R36, BOX-R1)."""

    removed: list[dict[str, str]] = field(default_factory=list)
    left_alone: list[dict[str, str]] = field(default_factory=list)

    def took(self, kind: str, name: str) -> None:
        """Note one thing the clean-up removed."""
        self.removed.append({"kind": kind, "name": name})

    def kept(self, kind: str, name: str, reason: str) -> None:
        """Note one thing the clean-up found and left where it was, and why."""
        self.left_alone.append({"kind": kind, "name": name, "reason": reason})

    def payload(self) -> dict[str, object]:
        """The ``cleanup.done`` payload the log catalogue asks for."""
        return {"removed": list(self.removed), "left_alone": list(self.left_alone), "created_by": "@devorg"}


@dataclass
class OwnedSweep:
    """The start-up clean-up of working copies and branches, removing only what dev-org made.

    The record of what dev-org created (``created.jsonl``) is the only proof
    of ownership (DEL-R36): a working copy or branch it does not name is left
    alone as ``no record``. Every decision lands in ``account``, which the
    caller writes as one ``cleanup.done`` record. Its methods are the sources
    the loop's branch and worktree reconcilers take; the git and process
    helpers behind them are handed in, so a test can replace each one.
    """

    list_worktrees: Callable[[], list[tuple[str, str]]]
    live: Callable[[str], bool]
    move_aside: Callable[[str], object]
    open_pr: Callable[[str], bool]
    delete_branch: Callable[[str], bool]
    created: CreatedThings = field(default_factory=lambda: CreatedThings(forms.state_dir()))
    account: CleanupAccount = field(default_factory=CleanupAccount)
    memory: LeftAloneMemory = field(default_factory=lambda: LeftAloneMemory(forms.state_dir()))
    _branches: dict[str, str] = field(default_factory=dict)
    _held: set[str] = field(default_factory=set)

    def news(self) -> CleanupAccount:
        """The account to write: all it removed, and only the left-alone things not told before.

        A thing kept for the same reason as at the last look is left out, so
        one leftover gets one line until its reason changes (BOX-R1).
        """
        return CleanupAccount(
            removed=list(self.account.removed), left_alone=self.memory.news(self.account.left_alone)
        )

    def worktrees(self) -> list[tuple[str, str]]:
        """Every worktree in the clone, remembering each one's branch for the ownership check."""
        found = self.list_worktrees()
        self._branches = dict(found)
        return found

    def is_live(self, path: str) -> bool:
        """Whether a process works in the worktree; a live one is kept as ``in use``."""
        live = self.live(path)
        if live:
            self._keep_copy(path, "in use")
        return live

    def remove(self, path: str) -> None:
        """Move a worktree aside only when the record shows dev-org made it."""
        issue = issue_number_from_branch(self._branches.get(path, "")) or ""
        if not self.created.owns(WORKING_COPY, issue, path):
            self._keep_copy(path, "no record")
            return
        self.move_aside(path)
        if pathlib.Path(path).exists():
            self._keep_copy(path, "could not be moved aside")
            return
        self.account.took("worktree", path)

    def _keep_copy(self, path: str, reason: str) -> None:
        """Keep a working copy, and with it the branch it has checked out."""
        self.account.kept("worktree", path, reason)
        self._held.add(self._branches.get(path, ""))

    def has_pr(self, branch: str) -> bool:
        """Whether a branch has an open pull request; such a branch is kept."""
        listed = self.open_pr(branch)
        if listed:
            self.account.kept("local_branch", branch, "open pull request")
        return listed

    def discard(self, branch: str) -> None:
        """Delete a local branch only when the record shows dev-org made it."""
        if branch in self._held:
            self.account.kept("local_branch", branch, "its working copy was kept")
            return
        issue = issue_number_from_branch(branch) or ""
        if not self.created.owns(LOCAL_BRANCH, issue, branch):
            self.account.kept("local_branch", branch, "no record")
            return
        if self.delete_branch(branch):
            self.account.took("local_branch", branch)
            return
        self.account.kept("local_branch", branch, "git refused to delete it")
