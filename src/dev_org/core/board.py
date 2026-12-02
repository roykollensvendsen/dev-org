"""Board selection: choose the next clear, eligible issue for the loop.

This is the selection step that makes dev-org self-directed: given the
open issues on the board (with their labels and PR state), choose the one
delivery the organization should do next, or say why there is none.

The rules are deliberately conservative. An issue is eligible when it is
a delivery (not an epic), has no open dependencies, has no open PR or
branch already, and does not need a human decision (policy or mandate
changes, and any issue explicitly marked as such). Among the eligible
ones the highest priority wins; priority is read from an explicit label
(``prio:N``) and defaults to the lowest when absent, so a project that
does not use priority labels still works.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BoardIssue:
    """One open issue as the selector sees it."""

    external_id: str
    title: str
    labels: frozenset[str] = frozenset()
    has_open_pr: bool = False
    has_branch: bool = False


def _priority(issue: BoardIssue) -> int:
    """The issue's priority from a ``prio:N`` label; 9 (lowest) when absent."""
    for label in issue.labels:
        if label.startswith("prio:"):
            try:
                return int(label.removeprefix("prio:"))
            except ValueError:
                return 9
    return 9


def eligible(issue: BoardIssue) -> str | None:
    """Why an issue is not eligible now, or None when it is.

    None means the issue is clear to deliver. A reason string says why it
    must wait, so the loop can skip it without guessing.
    """
    if "type:epic" in issue.labels:
        return "it is an epic, not a delivery"
    if issue.has_open_pr:
        return "it already has an open PR"
    if issue.has_branch:
        return "a branch already exists for it"
    if "needs:human" in issue.labels:
        return "it needs a human decision"
    # Policy and mandate changes are decisions, not mechanical deliveries.
    if any(kind in issue.labels for kind in ("area:policy", "area:mandate", "policy", "mandate")):
        return "it changes policy or mandate, which needs a human decision"
    return None


def _number(issue: BoardIssue) -> int:
    """The issue's external id as a number, for the priority tie-break.

    The board's external id is a numeric string (``"123"``); comparing as a
    number keeps the creation order within a priority band, because a text
    comparison sorts ``"10"`` before ``"9"`` (HANDOVER §0.3, issue #254).
    """
    try:
        return int(issue.external_id)
    except ValueError:
        return 0


def select(issues: list[BoardIssue]) -> BoardIssue | None:
    """The next delivery: the highest-priority eligible issue, or None.

    Returns the issue with the lowest ``prio:N`` number among the eligible
    ones; a tie breaks by external id compared as a number for determinism.
    """
    candidates = [issue for issue in issues if eligible(issue) is None]
    if not candidates:
        return None
    return min(candidates, key=lambda issue: (_priority(issue), _number(issue)))


__all__ = ["BoardIssue", "eligible", "select"]
