"""A draft whose checks failed stays open for the retry (issue #942).

A delivery whose local checks fail used to become a draft that was closed at
once, and the next attempt started again from main, throwing away sound work
that only hit one fault. Now such a draft stays open: the loop picks its
issue again, and the retry continues on the same branch and pull request,
brought up to date with main by the usual catch-up.

This module is pure policy over a contract: it asks the gateway only whether
an open pull request exists for a branch, never how the gateway finds it
(ADR-DEV-012).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.model.board.lifecycle import OUTCOME_FAILED

if TYPE_CHECKING:
    from collections.abc import Callable


@runtime_checkable
class OpenPrLookup(Protocol):
    """What telling a continued attempt from a new start needs from the gateway."""

    def find_pr(self, *, branch: str) -> str | None:
        """The open pull request on ``branch``, or None."""
        ...


def stays_open(outcome_kind: str) -> bool:
    """Whether a draft of this outcome is kept open for the retry.

    Only a failed attempt (its checks or a criterion failed) is kept: the
    code is sound enough to build on. A partial or stopped attempt keeps its
    own handling (the split proposal, the human decision).
    """
    return outcome_kind == OUTCOME_FAILED


def event(
    kind: str, *, task_id: str, attempt_id: str, external_id: str, payload: dict[str, object]
) -> dict[str, object]:
    """One delivery trace record of this module's two kinds."""
    return {
        "event_type": kind,
        "task_id": task_id,
        "attempt_id": attempt_id,
        "external_id": external_id,
        "source": "dev-org",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": payload,
    }


def note_continued(
    gateway: object,
    git: Callable[..., str],
    emit: Callable[[dict[str, object]], None],
    *,
    branch: str,
    ids: tuple[str, str, str],
) -> str | None:
    """Write ``delivery.continued`` when an open draft already holds ``branch``.

    ``ids`` is the task, attempt and issue. The record names the pull request
    and the commit the retry starts from, so the trace says the attempt
    continued instead of starting again. Returns the pull request continued;
    None, and nothing written, when there is none or the gateway cannot tell.
    """
    if not isinstance(gateway, OpenPrLookup):
        return None
    try:
        pr = gateway.find_pr(branch=branch)
    except OSError, RuntimeError, ValueError:
        # A lookup failure only drops the trace line, never the delivery.
        return None
    if not pr:
        return None
    head = git("rev-parse", "HEAD").strip()
    task_id, attempt_id, external_id = ids
    payload: dict[str, object] = {"branch": branch, "pr": pr, "from_commit": head, "issue": external_id}
    emit(
        event(
            "delivery.continued",
            task_id=task_id,
            attempt_id=attempt_id,
            external_id=external_id,
            payload=payload,
        )
    )
    return pr


def keep_open(
    emit: Callable[[dict[str, object]], None],
    *,
    ids: tuple[str, str, str],
    branch: str,
    pr: str,
    head_sha: str,
) -> None:
    """Write ``delivery.draft_kept_for_retry``: the draft stays open, nothing is closed."""
    task_id, attempt_id, external_id = ids
    payload: dict[str, object] = {"branch": branch, "pr": pr, "head_sha": head_sha, "issue": external_id}
    emit(
        event(
            "delivery.draft_kept_for_retry",
            task_id=task_id,
            attempt_id=attempt_id,
            external_id=external_id,
            payload=payload,
        )
    )


def branch_base(git: Callable[..., str], branch: str) -> str:
    """Where a delivery branch that is missing here starts from.

    The pushed branch of a kept draft, when origin has one, so a retry on a
    fresh clone or after its local branch was removed still starts from the
    first attempt's last commit; otherwise origin's main, or main with no
    remote (a local test repository).
    """
    if not git("remote").strip():
        return "main"
    if git("ls-remote", "origin", f"refs/heads/{branch}").strip():
        git("fetch", "-q", "origin", f"refs/heads/{branch}:refs/remotes/origin/{branch}")
        return f"origin/{branch}"
    return "origin/main"
