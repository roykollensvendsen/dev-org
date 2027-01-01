"""Which open pull requests stand still, read from GitHub's rows (issue #4808).

The loop at its open pull request limit mends the oldest of these. A row is
what ``gh pr list --json`` prints; the caller reads it, this only decides.
"""

from __future__ import annotations

import re

from dev_org.core.board.loop.board_loop.open_pr_limit import BEHIND_IN_CONFLICT, RED_CHECK, StuckPr

_CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", re.IGNORECASE)
_RED = {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}


def _is_red(row: dict[str, object]) -> bool:
    """Whether a check on the pull request's head ended red."""
    checks = row.get("statusCheckRollup")
    if not isinstance(checks, list):
        return False
    states = {str(c.get("conclusion") or c.get("state") or "").upper() for c in checks if isinstance(c, dict)}
    return bool(states & _RED)


def _why(row: dict[str, object]) -> str | None:
    """Why the pull request stands still, or None when it does not."""
    if _is_red(row):
        return RED_CHECK
    if str(row.get("mergeable") or "").upper() == "CONFLICTING":
        return BEHIND_IN_CONFLICT
    return None


def stuck_from(rows: list[dict[str, object]]) -> list[StuckPr]:
    """The open, non-draft pull requests that are red or in conflict, each with the issue it closes."""
    stuck: list[StuckPr] = []
    for row in rows:
        closes = _CLOSES.search(str(row.get("body") or ""))
        why = None if row.get("isDraft") else _why(row)
        if closes is None or why is None:
            continue
        opened = str(row.get("createdAt") or "")
        # The board names an issue by its bare number, so the mend finds its holder.
        stuck.append(StuckPr(closes.group(1), str(row.get("number") or ""), why, opened))
    return stuck


__all__ = ["stuck_from"]
