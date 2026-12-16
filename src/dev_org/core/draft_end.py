"""A draft kept open for retries still ends (issue #945).

A failed draft stays open so the retry continues it (issue #942). Without an
end, an issue too large for one delivery would fail on the same draft for
ever, and a branch that no longer applies to main would be carried along.

Two endings close the draft under a ``partial/`` tag:

- the third failed attempt in a row on the same draft: the runner then marks
  the issue ``needs:split``, because an issue that keeps failing is too large;
- a branch that could not be brought up to date with main: the runner has
  already moved the branch onto main, so the open draft is closed and the
  attempt opens a new pull request from main.

A fault shared with other deliveries (a refusal before the engine, a lost
checkout, a missing key) never reaches the draft, so it neither counts toward
the three nor resets them, the same rule the engine ledger keeps.

The streak lives beside the repository's own git data, keyed by branch, like
the retry's failure record. This module asks the gateway only for the
contract (find the open pull request, release it), never how (ADR-DEV-012).
"""

from __future__ import annotations

import pathlib
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.lifecycle import OUTCOME_FAILED

if TYPE_CHECKING:
    from collections.abc import Callable

#: The failed attempts in a row after which a kept draft is closed.
FAILURE_LIMIT = 3

#: The ledger's word for a fault shared with other deliveries.
SHARED_FAULT = "fault"


def next_streak(streak: int, ending: str) -> int:
    """The failures in a row after an attempt that ended in ``ending``.

    A failed attempt adds one; a shared fault leaves the streak as it was;
    any other ending (complete, partial) starts it again from nothing.
    """
    if ending == OUTCOME_FAILED:
        return streak + 1
    if ending == SHARED_FAULT:
        return streak
    return 0


def _streak_path(git: Callable[..., str], branch: str) -> pathlib.Path:
    """Where the failures in a row on ``branch``'s draft are kept."""
    common = pathlib.Path(git("rev-parse", "--path-format=absolute", "--git-common-dir").strip())
    return common / "dev-org-retry" / f"{branch.replace('/', '__')}.streak"


def read_streak(git: Callable[..., str], branch: str) -> int:
    """The failures in a row kept for ``branch``, or none."""
    try:
        return max(int(_streak_path(git, branch).read_text().strip()), 0)
    except OSError, ValueError:
        return 0


def _write_streak(git: Callable[..., str], branch: str, streak: int) -> None:
    """Keep ``streak`` for ``branch``; nothing is kept for an empty streak."""
    path = _streak_path(git, branch)
    if streak <= 0:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{streak}\n")


def third_failure(git: Callable[..., str], branch: str, *, continued: bool) -> bool:
    """Count one failed attempt on ``branch``; True when it is the third in a row.

    ``continued`` says the attempt continued an open draft; a new draft starts
    the streak from nothing. The streak starts again once it reaches the
    limit, because the draft is then closed.
    """
    streak = next_streak(read_streak(git, branch) if continued else 0, OUTCOME_FAILED)
    ended = streak >= FAILURE_LIMIT
    _write_streak(git, branch, 0 if ended else streak)
    return ended


def _remote_head(git: Callable[..., str], branch: str) -> str:
    """The commit origin holds for ``branch``, or "" when it cannot tell."""
    try:
        if not git("remote").strip():
            return ""
        line = git("ls-remote", "origin", f"refs/heads/{branch}").strip()
    except OSError, RuntimeError, ValueError:
        return ""
    return line.split()[0] if line else ""


def close_restarted(
    gateway: object,
    git: Callable[..., str],
    emit: Callable[[dict[str, object]], None],
    *,
    branch: str,
    ids: tuple[str, str, str],
) -> str:
    """Close the open draft of a branch that had to start again from main.

    The runner calls this when the catch-up could not bring ``branch`` up to
    date and moved it onto main. The draft is released under a ``partial/``
    tag and ``delivery.draft_closed`` names it, so the attempt opens a new
    pull request. ``ids`` is the task, attempt and issue. Returns the tag, or
    "" when there was no draft or it could not be closed.
    """
    find = getattr(gateway, "find_pr", None)
    release = getattr(gateway, "release_partial_pr", None)
    if not callable(find) or not callable(release):
        return ""
    task_id, attempt_id, external_id = ids
    try:
        pr = find(branch=branch)
        if not pr:
            return ""
        tag = str(release(pr=pr, branch=branch, head_sha=_remote_head(git, branch), issue=external_id))
    except OSError, RuntimeError, ValueError:
        return ""  # a failed close leaves the draft for the merge gate's backstop
    _write_streak(git, branch, 0)
    payload: dict[str, object] = {"pr": pr, "branch": branch, "tag": tag, "reason": "branch_did_not_apply"}
    emit(
        {
            "event_type": "delivery.draft_closed",
            "task_id": task_id,
            "attempt_id": attempt_id,
            "external_id": external_id,
            "source": "dev-org",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": payload,
        }
    )
    return tag
