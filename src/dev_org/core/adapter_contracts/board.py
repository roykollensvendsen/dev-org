"""The board contract every board adapter fulfils (section 4, issue #3454).

The core defines what it needs from a board (ADR-DEV-043): ``BoardAdapter``
reads and writes the issues, and ``MilestoneBoard`` lists one milestone's
issues (BOARD-R26, issue #3550). The GitHub, Redmine and local file boards
fit it, and the board contract ``gateway@1`` names these same protocols.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class MilestoneBoard(Protocol):
    """A board that lists the issues of one milestone."""

    def milestone_issues(self, title: str) -> list[dict[str, object]]:
        """Each issue of the milestone ``title``, with its state and its criteria count.

        Each is ``number``, ``state``, ``state_reason`` and ``criteria_count``.
        ``state`` is ``open`` or ``closed``; ``criteria_count`` is the number of
        acceptance criteria the issue's body holds (BOARD-R26). An unknown title
        gives an empty list.
        """
        ...


@runtime_checkable
class BoardAdapter(Protocol):
    """A board's read/write contract (section 4)."""

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return external ID, revision, and changed fields since last fetch."""
        ...

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return one issue with its dependencies in the common work model."""
        ...

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Update only the owned fields of an issue."""
        ...
