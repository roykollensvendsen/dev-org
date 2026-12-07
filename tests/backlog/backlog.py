"""Constructed-backlog scenarios: run the loop end to end over a file board.

Each scenario builds a backlog through the same file-based board adapter
the A87 synthetic-board test uses (``LocalBoard.save_issue``), runs the
BoardLoop through ``--repo local:<dir>`` (issue #335 AC4), and asserts
the event trail. A scenario documents in its docstring the failure class
it injects; every new failure class adds exactly one scenario (issue
#444).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.board_loop import BoardLoop
from dev_org.gateway.local import LocalBoard
from dev_org.service import _fetch_open_issues

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.core.board import BoardIssue


def issue_file(number: str, title: str, labels: list[str], body: str) -> dict[str, object]:
    """One issue in the shape ``LocalBoard.save_issue`` stores (A87)."""
    return {
        "external_id": number,
        "internal_id": number,
        "title": title,
        "state": "Open",
        "labels": labels,
        "body": body,
    }


def build_backlog(directory: Path, issues: list[dict[str, object]]) -> None:
    """Save the issues through the local board adapter, one file each."""
    board = LocalBoard(directory)
    for issue in issues:
        board.save_issue(str(issue["external_id"]), issue)


class Recorded:
    """A deliver double that records which issues started, and the events."""

    def __init__(self) -> None:
        """Start with no deliveries and no events."""
        self.started: list[str] = []
        self.events: list[tuple[str, dict[str, object]]] = []

    def deliver(self, chosen: BoardIssue) -> str:
        """Record the delivery and return a fake PR number."""
        self.started.append(chosen.external_id)
        return f"PR-{chosen.external_id}"

    def on_event(self, event_type: str, payload: dict[str, object]) -> None:
        """Record one loop event."""
        self.events.append((event_type, payload))


def run_once(directory: Path, recorded: Recorded) -> None:
    """One loop pass over the backlog directory, with the events recorded."""
    loop = BoardLoop(
        fetch=lambda: _fetch_open_issues(f"local:{directory}"),
        deliver=recorded.deliver,
        on_event=recorded.on_event,
    )
    loop.run_once()


def picked(recorded: Recorded) -> list[str]:
    """The issues the loop picked, in order, from the recorded events."""
    return [
        str(payload.get("external_id") or "")
        for event_type, payload in recorded.events
        if event_type == "loop.picked"
    ]


def ready_body() -> str:
    """A complete BOARD-R4 slice body: why, criteria, files and dependencies.

    The parser reads the whole grammar (BOARD-R4, issue #398): a body that
    only carries the file list is no slice, and the loop never picks one.
    """
    return (
        "## Why\n\nNeeded.\n\n"
        "## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
        "## Expected files\n\n- src/x.py\n\n"
        "## Depends on\n\n- nothing\n"
    )
