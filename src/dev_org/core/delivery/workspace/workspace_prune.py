"""A merged delivery's workspace is removed, freeing room (issue #1225).

On 16 December the loop ran one delivery instead of two: the disk under the
work folder had room for one place, because 101 delivery workspaces sat
there, most for issues whose pull request was merged and whose work was on
main. Nothing removed them.

:class:`WorkspacePrune` looks at every workspace under one project's work
folder. A workspace whose pull request is merged, with no uncommitted change
and no commit the pull request does not hold, is removed with
``git worktree remove`` and a ``workspace.removed`` event names the issue and
the bytes freed. Every other workspace is kept, and a ``workspace.kept``
event names it with the reason once, not on every cycle.

The module knows only two plain callables, one that runs a git command in a
folder and one that answers what pull request a branch has; the caller wires
the concrete runner and gateway (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

    #: Runs one git command in a folder; returns its exit code and stdout.
    type Git = Callable[[pathlib.Path, tuple[str, ...]], tuple[int, str]]

#: The trace event a removed workspace writes.
REMOVED_EVENT: Final = "workspace.removed"
#: The trace event a kept workspace writes, once per reason.
KEPT_EVENT: Final = "workspace.kept"


@dataclass(frozen=True)
class PullRequest:
    """What the caller knows of a branch's pull request: its state and head commit."""

    state: str  # "OPEN", "CLOSED" or "MERGED"
    head_sha: str = ""


def _issue(folder: pathlib.Path) -> str:
    """The issue number a workspace folder ``<n>-<slug>`` is for, or its name."""
    head = folder.name.split("-", 1)[0]
    return head if head.isdigit() else folder.name


def _unpushed(git: Git, folder: pathlib.Path, head_sha: str) -> bool:
    """Whether the workspace holds a commit its pull request does not."""
    if head_sha:
        return git(folder, ("merge-base", "--is-ancestor", "HEAD", head_sha))[0] != 0
    code, ahead = git(folder, ("rev-list", "--count", "HEAD", "--not", "--remotes"))
    return code != 0 or ahead.strip() != "0"


def keep_reason(git: Git, folder: pathlib.Path, pull_request: PullRequest | None) -> str | None:
    """Why ``folder`` must be kept, or None when it may be removed."""
    reason: str | None = None
    if pull_request is None:
        reason = "no pull request"
    elif pull_request.state == "OPEN":
        reason = "pull request open"
    elif pull_request.state != "MERGED":
        reason = "pull request closed unmerged"
    else:
        code, status = git(folder, ("status", "--porcelain"))
        if code != 0 or status.strip():
            reason = "uncommitted change"
        elif _unpushed(git, folder, pull_request.head_sha):
            reason = "unpushed commit"
    return reason


class WorkspacePrune:
    """Remove merged, clean delivery workspaces; name each kept one once."""

    def __init__(
        self,
        work_root: pathlib.Path,
        *,
        git: Git,
        pull_request: Callable[[str], PullRequest | None],
        emit: Callable[[str, dict[str, object]], None],
    ) -> None:
        """Bind the prune to a work folder, a git runner, the PR lookup and the event sink."""
        self.work_root = work_root
        self._git = git
        self._pull_request = pull_request
        self._emit = emit
        self._named: dict[str, str] = {}

    def run(self) -> int:
        """Look at every workspace once; return how many were removed."""
        if not self.work_root.is_dir():
            return 0
        removed = 0
        for folder in sorted(self.work_root.iterdir()):
            if (folder / ".git").is_file() and self._visit(folder):
                removed += 1
        return removed

    def _visit(self, folder: pathlib.Path) -> bool:
        branch = self._git(folder, ("rev-parse", "--abbrev-ref", "HEAD"))[1].strip()
        reason = keep_reason(self._git, folder, self._pull_request(branch) if branch else None)
        issue = _issue(folder)
        if reason is None:
            freed = forms.dir_size(folder)
            if self._git(folder, ("worktree", "remove", str(folder)))[0] == 0:
                self._named.pop(str(folder), None)
                self._emit(REMOVED_EVENT, {"issue": issue, "workspace": str(folder), "freed_bytes": freed})
                return True
            reason = "git worktree remove failed"
        if self._named.get(str(folder)) != reason:
            self._named[str(folder)] = reason
            self._emit(KEPT_EVENT, {"issue": issue, "workspace": str(folder), "reason": reason})
        return False


__all__ = ["KEPT_EVENT", "REMOVED_EVENT", "PullRequest", "WorkspacePrune", "keep_reason"]
