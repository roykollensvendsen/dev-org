"""Work an aborted delivery left behind is kept, never a stop (t-GH-1103).

A delivery cut off mid-work (a restart, a crash) can leave uncommitted
changes in its working folder. The next attempt used to refuse to start over
them, and every later attempt refused the same way, so the issue was never
delivered. Now the work is kept aside under a label naming the issue and the
time, a durable ``refs/kept/...`` reference points at it, the folder is
cleaned, the trace records where the work went and how to restore it, and the
delivery continues. In worktree mode the kept work carries the same label the
abort path writes, so the attempt that follows reapplies it into the fresh
folder and builds on it; an engine that keeps sessions (Claude Code) resumes
its own aborted session by its id on its side.

This module is policy over two callables, git and the trace writer; it knows
nothing about which engine runs.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

#: The trace event naming where kept work went and how to restore it.
KEPT_EVENT = "delivery.kept_aborted_work"


class AbortedWorkError(RuntimeError):
    """Uncommitted work could not be kept, so the delivery refuses to touch it."""


def _changed_files(status: str) -> list[str]:
    return [line.split()[-1] for line in status.splitlines() if line.split()]


def refuse_foreign(git: Callable[..., str], *, branch: str) -> None:
    """Refuse dirt in a folder that is not the delivery's own, never touching it.

    In worktree mode the operator's main checkout is checked before the
    delivery has a folder of its own; work there is the operator's, so it
    still stops the delivery rather than being moved aside.
    """
    files = _changed_files(git("status", "--porcelain").strip())
    if files:
        message = (
            f"branch {branch} has uncommitted work from an aborted delivery "
            f"({', '.join(files[:10])}) in a folder that is not the delivery's own; "
            "refusing to touch it. Keep or discard it by hand, then retry."
        )
        raise AbortedWorkError(message)


def keep(
    git: Callable[..., str],
    emit: Callable[[dict[str, object]], None],
    *,
    branch: str,
    workspace: pathlib.Path,
    ids: tuple[str, str, str] | None,
) -> str | None:
    """Keep the folder's uncommitted work aside and clean it; return the kept ref.

    ``git`` runs in the delivery's folder. ``ids`` is the task, attempt and
    issue, or None when the caller has none (the trace line is then skipped).
    Returns None when the folder was already clean.
    """
    status = git("status", "--porcelain").strip()
    if not status:
        return None
    files = _changed_files(status)
    issue = ids[2] if ids is not None else branch
    moment = datetime.now(UTC)
    # The label matches the abort path's, so the reapply step finds it (t-GH-459).
    label = f"dev-org preserved {issue} on {branch} at {moment.strftime('%Y-%m-%dT%H:%M:%SZ')}"
    git("stash", "push", "--include-untracked", "-m", label)
    if git("status", "--porcelain").strip():
        message = f"uncommitted work on {branch} could not be kept aside; refusing to discard it"
        raise AbortedWorkError(message)
    sha = git("rev-parse", "stash@{0}").strip()
    ref = f"refs/kept/{issue}/{moment.strftime('%Y%m%dT%H%M%SZ')}"
    git("update-ref", ref, sha)
    if ids is not None:
        emit(
            {
                "event_type": KEPT_EVENT,
                "task_id": ids[0],
                "attempt_id": ids[1],
                "external_id": issue,
                "source": "dev-org",
                "occurred_at": moment.isoformat(),
                "payload": {
                    "issue": issue,
                    "branch": branch,
                    "files": files,
                    "stash": label,
                    "ref": ref,
                    "commit": sha,
                    "restore": f"git -C {workspace} stash apply {ref}",
                },
            }
        )
    return ref
