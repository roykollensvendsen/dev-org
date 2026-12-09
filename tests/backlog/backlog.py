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

from dev_org.core.board import BoardIssue, slice_reasons
from dev_org.core.board_loop import BoardLoop
from dev_org.gateway.local import LocalBoard
from dev_org.service import _fetch_open_issues

if TYPE_CHECKING:
    from pathlib import Path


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


def first_skip_reason(issue: BoardIssue, peers: list[BoardIssue]) -> str | None:
    """The first slice reason an issue is held, or None when it is clear.

    The loop's default selector is :func:`pick`, whose readiness rules are
    ``slice_reasons``; wiring the same reasons into ``skip_reason`` keeps the
    ``loop.skipped`` event trail consistent with the pick (issue #444 AC1).
    """
    reasons = slice_reasons(issue, peers)
    return reasons[0] if reasons else None


def run_once(directory: Path, recorded: Recorded) -> None:
    """One loop pass over the backlog directory, with the events recorded.

    The loop reports every non-eligible issue as a ``loop.skipped`` with its
    slice reason, so a scenario can assert the full event trail — what was
    picked, what was skipped and why, and what was delivered (issue #444).
    """
    loop = BoardLoop(
        fetch=lambda: _fetch_open_issues(f"local:{directory}"),
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        skip_reason=first_skip_reason,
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


def ready_body_depends(*numbers: int) -> str:
    """A ready BOARD-R4 slice body that waits on the given issue numbers.

    Same grammar as :func:`ready_body` but the ``## Depends on`` list names
    the given issues, so the local reader resolves them as open when they
    are also on the board and the pick holds the dependant (issue #444).
    """
    lines = "\n".join(f"- #{number}" for number in numbers) or "- nothing"
    return (
        "## Why\n\nNeeded.\n\n"
        "## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
        "## Expected files\n\n- src/x.py\n\n"
        f"## Depends on\n\n{lines}\n"
    )
