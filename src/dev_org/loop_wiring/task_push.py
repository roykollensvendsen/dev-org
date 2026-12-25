"""The loop's look at task changes the tracker has not shown yet (issue #4397).

dev-org keeps every task change in its own store first
(:mod:`dev_org.backlog.tracker_push`). This module hands that push the GitHub
adapter as its tracker, and gives the merge pass one call that tries every
pending change again on each look, writing each try to the trace.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from dev_org.backlog import tracker_push

if TYPE_CHECKING:
    from collections.abc import Callable


class IssueAdapter(Protocol):
    """The two calls of the GitHub adapter the push needs."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """One issue with its state and labels."""
        ...

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Set an issue's owned fields."""
        ...


class GitHubTracker:
    """The GitHub adapter seen as a tracker: a task's state and labels.

    GitHub keeps dependencies in the issue's text, which this tracker does
    not rewrite, so it neither writes nor reports ``depends_on``; the store
    keeps them.
    """

    def __init__(self, adapter: IssueAdapter) -> None:
        """Keep the adapter that reaches GitHub."""
        self.adapter = adapter

    def read_task(self, number: int) -> dict[str, Any]:
        """The issue's state and labels on GitHub."""
        issue = self.adapter.read_issue(str(number))
        labels = issue.get("labels")
        return {"state": issue.get("state"), "labels": list(labels) if isinstance(labels, list) else []}

    def write_task(self, number: int, fields: dict[str, Any]) -> None:
        """Set the issue's state and labels on GitHub."""
        owned: dict[str, object] = {key: fields[key] for key in ("state", "labels") if key in fields}
        if owned:
            self.adapter.update_issue(str(number), owned)


def look(tracker: tracker_push.Tracker | None, record: Callable[[str, dict[str, object]], None]) -> str:
    """Push every pending task change once, and say in one line where they stand."""
    if tracker is None:
        return "task changes: not pushed, no tracker can be reached"
    left = tracker_push.push_pending(tracker, record)
    if left:
        return f"task changes: {left} still waiting for the tracker"
    return "task changes: all shown on the tracker"
