"""A leftover folder at a delivery's workspace path never blocks it (issue #1210).

On 16 December a folder at a delivery's workspace path held only
``.devorg/report.json`` and no git worktree. ``git worktree add`` refuses a
path that already exists, so every later attempt on that issue ended at the
prepare step at once, until the supervisor moved the folder aside by hand.

Before the worktree is added, :func:`clear_leftover` looks at the path. A
folder there that is not a git worktree, and that no other live attempt
holds, is moved whole into the state folder's ``keep/<date>/`` tree (see
:mod:`dev_org.core.board.loop.keep`) and a ``delivery.stale_workspace_moved`` event names
both paths. Nothing is deleted. A folder another live attempt holds is left
alone, so this never touches work in progress.

The module knows only folders and claims, never an engine or an adapter
(ADR-DEV-012); the caller chooses the folders and the event sink.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from dev_org.core.board.loop import keep
from dev_org.core.delivery.attempts import attempt_claim

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

    from dev_org.foundation.state.models import Attempt

#: The trace event a moved leftover folder writes.
MOVED_EVENT: Final = "delivery.stale_workspace_moved"


def is_worktree(folder: pathlib.Path) -> bool:
    """Whether ``folder`` is a git worktree or checkout: it holds a ``.git`` entry."""
    return (folder / ".git").exists()


def clear_leftover(
    folder: pathlib.Path,
    *,
    state_root: pathlib.Path,
    claims_root: pathlib.Path,
    owner: Attempt | None,
    emit: Callable[[dict[str, object]], None],
) -> pathlib.Path | None:
    """Move a leftover non-worktree folder at ``folder`` aside; return where it went.

    The issue is the owner's task number, or the folder's name (the branch)
    when there is no owner, the same rule the unfinished-work guard uses.
    Returns None, touching nothing, when there is no folder, when it is a git
    worktree, or when a live attempt other than ``owner`` holds the issue.
    """
    if not folder.exists() or is_worktree(folder):
        return None
    issue = (owner.task_id.removeprefix("t-") if owner else "") or folder.name
    holder = attempt_claim.live_holder(claims_root, issue)
    if holder is not None and (owner is None or holder.attempt_id != owner.id):
        return None
    aside = keep.set_aside(folder, state_root)
    emit(
        {
            "event": MOVED_EVENT,
            "task_id": owner.task_id if owner else "",
            "attempt_id": owner.id if owner else "",
            "issue": issue,
            "from": str(folder),
            "to": str(aside.kept),
            **keep.left_out_fields(aside.left_out),
        }
    )
    return aside.kept


__all__ = ["MOVED_EVENT", "clear_leftover", "is_worktree"]
