"""Judge whether a merged pull request left its issue open by mistake (issue #5683, BOARD-R51).

A complete pull request closes its issue when it merges. When that fails, the
finished work still looks unfinished, and the loop may start it again. The
caller hands over each issue a merge should have closed; this rule says which
of them is still open with no good reason. It closes nothing (GIT-R24).
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping


def left_open(merge: Mapping[str, object]) -> bool:
    """Whether dev-org's own merge should have closed this issue, and it is open still.

    ``merge`` names the ``issue`` and its ``issue_state``, the ``pr``, when it
    ``merged_at``, whether it is dev-org's ``own``, and when the issue was
    ``reopened_at``, empty for one never reopened.
    """
    if merge.get("issue_state") != "open" or not merge.get("own"):
        return False
    return not _reopened_after(str(merge.get("reopened_at") or ""), str(merge["merged_at"]))


def _reopened_after(reopened_at: str, merged_at: str) -> bool:
    """Whether somebody opened the issue again after the merge, so it is open on purpose."""
    return bool(reopened_at) and datetime.fromisoformat(reopened_at) > datetime.fromisoformat(merged_at)


def words(merge: Mapping[str, object]) -> str:
    """The finding in words, naming the pull request beside the issue."""
    return f"PR #{merge['pr']} merged at {merge['merged_at']}, but its issue #{merge['issue']} is still open"


__all__ = ["left_open", "words"]
