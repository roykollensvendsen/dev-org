"""Keep a stopped attempt's work and bring it back (module map, slice D4).

When an attempt ends without opening a pull request, its uncommitted work
is stashed into the shared repository under a stable label naming the issue
and the interruption time (t-GH-459, DEL-R8): never overwritten, never
silently discarded. The next attempt of the same issue applies the newest
such stash into its fresh tree, once (t-GH-524). The delivery runner used to
hold these steps itself; they now take the folder and the git binding they
need, and nothing here imports the runner (issue #2041).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core import aborted_work
from dev_org.core.delivery_error import DeliveryError

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

    from dev_org.state.models import Attempt, Task

    #: Git run in the delivery's active tree: ``git(*args)`` returns stdout.
    Git = Callable[..., str]
    #: Git run in a given folder: ``git_at(cwd, *args)`` returns stdout.
    GitAt = Callable[..., str]


def worktree_listed(git_at: GitAt, *, workspace: pathlib.Path, worktree: pathlib.Path) -> bool:
    """Whether the shared checkout still lists ``worktree`` as one of its trees."""
    listed = git_at(workspace, "worktree", "list", "--porcelain")
    return f"worktree {worktree}" in listed


@dataclass(frozen=True)
class Run:
    """The attempt whose work an event names: its task, attempt, issue and branch."""

    task: Task
    attempt: Attempt
    external_id: str
    branch: str


def run_event(event_type: str, run: Run, *, label: str) -> dict[str, object]:
    """The trace event naming the kept or reused work of one attempt."""
    return {
        "event_type": event_type,
        "task_id": run.task.id,
        "attempt_id": run.attempt.id,
        "external_id": run.external_id,
        "source": "dev-org",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"branch": run.branch, "issue": run.external_id, "label": label},
    }


def preserve_dirty_tree(git: Git, *, workspace: pathlib.Path, branch: str, external_id: str) -> str:
    """Stash the tree's uncommitted work if there is any; return the recovery note or empty."""
    if not git("status", "--porcelain").strip():
        return ""
    return stash_uncommitted_work(git, workspace=workspace, branch=branch, external_id=external_id)


def stash_uncommitted_work(git: Git, *, workspace: pathlib.Path, branch: str, external_id: str) -> str:
    """Stash the tree's uncommitted work into the shared repository; return a note.

    Worktrees share one object store, so the stash lands in the shared
    repository under a label naming the issue and the time. The note names
    the shared ``workspace`` and how to list the stash. A tree that still
    differs after the push refuses rather than drop the work (issue #176).
    """
    message = stash_message(branch=branch, external_id=external_id)
    git("stash", "push", "--include-untracked", "-m", message)
    if git("status", "--porcelain").strip():
        refusal = (
            f"aborted delivery for {external_id} left uncommitted work that "
            "could not be stashed; refusing to discard it. Recover by hand, "
            "then retry."
        )
        raise DeliveryError(refusal)
    return (
        f'aborted work preserved as stash "{message}" in {workspace} (recover: git -C {workspace} stash list)'
    )


def stash_message(*, branch: str, external_id: str) -> str:
    """The stable label naming an aborted delivery's preserved work (t-GH-459, DEL-R8).

    The time makes each label unique, so repeated aborts of one issue each
    get their own stash entry and never overwrite an earlier one.
    """
    moment = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return f"dev-org preserved {external_id} on {branch} at {moment}"


def preserved_stash_for(git: Git, *, branch: str, external_id: str) -> str | None:
    """The ``stash@{N}`` name of the newest preserved stash for this delivery, or None.

    ``git stash list`` prints newest first and shows each label as
    ``On <branch>: <label>``, so the first subject holding this delivery's
    marker is the freshest work an earlier attempt kept.
    """
    try:
        stash_list = git("stash", "list", "--format=%gd%x09%gs").strip()
    except DeliveryError:
        return None  # no stash list in this repository
    prefix = f"dev-org preserved {external_id} on {branch}"
    for line in stash_list.splitlines():
        ref, _, subject = line.partition("\t")
        if prefix in subject.strip():
            return ref.strip()
    return None


def reapply_preserved_work(git: Git, *, branch: str, external_id: str) -> str | None:
    """Apply the newest preserved stash into the tree ``git`` runs in, drop it, return its name.

    Returns None when there is nothing to reapply. A stash that no longer
    applies (main moved under it) restores the fresh tree, keeps the stash
    for a person, and raises a documented blockage rather than overwrite it.
    """
    stash = preserved_stash_for(git, branch=branch, external_id=external_id)
    if stash is None:
        return None
    try:
        git("stash", "apply", stash)
    except DeliveryError:
        _restore_fresh_tree(git, stash=stash, branch=branch, external_id=external_id)
    # Dropping it makes a restart apply the same work exactly once.
    git("stash", "drop", stash)
    return stash


@dataclass(frozen=True)
class Keeping:
    """The runner's bindings that keeping or restoring one tree's work needs.

    ``activate`` routes the runner's git into a tree (``None`` clears it);
    ``remove`` takes a branch's worktree down once its work is kept.
    """

    git: Git
    git_at: GitAt
    workspace: pathlib.Path
    emit: Callable[[dict[str, object]], None]
    activate: Callable[[pathlib.Path | None], None]
    remove: Callable[[str], None]


def preserve_aborted_worktree(keeping: Keeping, root: pathlib.Path, run: Run) -> str:
    """Stash an aborted attempt's uncommitted work, report it, remove its tree (t-GH-459).

    Returns the recovery note, or empty when the tree was clean or gone.
    """
    worktree = root / run.branch
    if not worktree_listed(keeping.git_at, workspace=keeping.workspace, worktree=worktree):
        keeping.activate(None)
        return ""
    keeping.activate(worktree)
    note = preserve_dirty_tree(
        keeping.git, workspace=keeping.workspace, branch=run.branch, external_id=run.external_id
    )
    if note:
        keeping.emit(run_event("attempt.preserved", run, label=note))
    keeping.remove(run.branch)
    return note


def reapply_and_report(git: Git, emit: Callable[[dict[str, object]], None], run: Run) -> None:
    """Bring an earlier aborted attempt's preserved work into this tree, once (t-GH-524)."""
    stash = reapply_preserved_work(git, branch=run.branch, external_id=run.external_id)
    if stash is not None:
        emit(run_event("attempt.reused", run, label=stash))


def keep_unfinished_work(
    keeping: Keeping, branch: str, *, attempt: Attempt | None, claim: Callable[[str, str], str]
) -> None:
    """Keep an aborted delivery's uncommitted work in a stash, clean the tree, go on.

    A refusal here repeated on every attempt (issue #1103), so the work is
    stashed under the issue and time and the trace names how to restore it.
    ``claim`` checks the issue's claim and returns the issue (issue #1178).
    """
    task_id, attempt_id = (attempt.task_id, attempt.id) if attempt else ("", "")
    issue = claim(task_id.removeprefix("t-") or branch, attempt_id)
    where = {"branch": branch, "issue": issue}
    kept = aborted_work.keep(keeping.git, workspace=keeping.workspace, error=DeliveryError, **where)
    if kept is not None:
        keeping.emit(aborted_work.kept_event(kept, task_id=task_id, attempt_id=attempt_id, **where))


def _restore_fresh_tree(git: Git, *, stash: str, branch: str, external_id: str) -> None:
    """Undo a conflicted apply, keep the stash, and raise the documented blockage."""
    git("reset", "--hard", "HEAD")
    git("clean", "-fd")
    message = (
        f"could not reapply the preserved work of an aborted delivery for "
        f"{external_id} (stash {stash}) onto {branch}; the preserved work is "
        "kept in the stash, recoverable by hand, and not overwritten. "
        "Resume it by hand, then retry."
    )
    raise DeliveryError(message)


__all__ = [
    "Keeping",
    "Run",
    "keep_unfinished_work",
    "preserve_aborted_worktree",
    "preserve_dirty_tree",
    "preserved_stash_for",
    "reapply_and_report",
    "reapply_preserved_work",
    "run_event",
    "stash_message",
    "stash_uncommitted_work",
    "worktree_listed",
]
