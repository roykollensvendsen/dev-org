"""Rewrite a delivery's history even when its work tree holds uncommitted changes.

``git filter-branch`` refuses to run while tracked files have staged or
unstaged changes ("Cannot rewrite branches: You have unstaged changes"), which
threw away whole engine attempts for a step that only adds trailers to commit
messages (issue #1680). The changes are set aside as a stash commit that is
never put on the shared stash stack, kept under a named ref so they cannot be
lost, the work tree is reset, the rewrite runs, and the changes are put back
in the work tree as they were. Untracked files do not block the rewrite and
are left alone.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery.errors import DeliveryError

if TYPE_CHECKING:
    from collections.abc import Callable

#: Where the set-aside changes are kept while (and, on a failed restore, after)
#: the rewrite runs; one ref per branch, so a later look can find them.
KEPT_REF_PREFIX = "refs/dev-org/uncommitted/"
_STASH_MESSAGE = "dev-org: uncommitted work kept around the trailer rewrite"


@dataclass(frozen=True)
class SetAside:
    """The uncommitted changes that were set aside around one rewrite."""

    files: tuple[str, ...]
    commit: str
    ref: str
    restored: bool


def uncommitted_tracked_files(git: Callable[..., str]) -> tuple[str, ...]:
    """The tracked files with staged or unstaged changes (untracked ones excluded)."""
    status = git("status", "--porcelain", "--untracked-files=no")
    return tuple(sorted({line[3:].strip() for line in status.splitlines() if line.strip()}))


def _put_back(git: Callable[..., str], commit: str) -> bool:
    """Apply the set-aside changes to the work tree; whether that worked."""
    for args in (("stash", "apply", "--index", commit), ("stash", "apply", commit)):
        try:
            git(*args)
        except DeliveryError:
            continue
        return True
    return False


def rewrite_keeping_uncommitted[T](
    git: Callable[..., str], branch: str, rewrite: Callable[[], T]
) -> tuple[T, SetAside | None]:
    """Run ``rewrite`` with any uncommitted tracked changes set aside, then put them back.

    ``git`` runs one git command in the work tree and raises ``DeliveryError``
    on failure. Returns the rewrite's result and what was set aside (``None``
    for a clean tree). When the changes cannot be put back in the work tree,
    they stay under ``SetAside.ref`` and ``restored`` is false; nothing is lost.
    """
    files = uncommitted_tracked_files(git)
    commit = git("stash", "create", _STASH_MESSAGE).strip() if files else ""
    if not commit:
        return rewrite(), None
    ref = KEPT_REF_PREFIX + branch
    git("update-ref", ref, commit)
    git("reset", "--hard", "--quiet")
    try:
        done = rewrite()
    finally:
        restored = _put_back(git, commit)
    if restored:
        git("update-ref", "-d", ref)
    return done, SetAside(files=files, commit=commit, ref=ref, restored=restored)


def set_aside_record(kept: SetAside, *, branch: str, task_id: str, attempt_id: str) -> dict[str, object]:
    """The trace event naming the uncommitted files kept around the trailer rewrite.

    The file names are in the event so a repeated pattern (an engine that
    always leaves the same file behind) can be seen across deliveries.
    """
    return {
        "event_type": "delivery.uncommitted_kept",
        "task_id": task_id,
        "attempt_id": attempt_id,
        "source": "dev-org",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {
            "branch": branch,
            "files": list(kept.files),
            "restored": kept.restored,
            "kept_ref": None if kept.restored else kept.ref,
            "commit": kept.commit,
        },
    }
