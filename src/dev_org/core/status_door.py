"""The front door the status and health commands read the board through (issue #3519).

A command may not reach an adapter (epic #3322). This door takes the board
reader the caller chose (ADR-DEV-012), the service's GitHub or local board,
and returns what ``dev-org status`` and ``dev-org health`` read of it: every
open issue as the selector sees it. ``dev-org ready-check`` reads the
states of an issue's dependencies and the size of the experts it names
through the same door (issue #3531). It knows only the contract of a reader,
never which board stands behind it. A failure to read is the caller's to
name, because each view says it in its own words.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Set as AbstractSet

    from dev_org.core.board import BoardIssue


class OpenIssueReads(Protocol):
    """What the door reads of a board: every open issue of one repository."""

    def __call__(self, repo: str, /) -> list[BoardIssue]:
        """Every open issue of ``repo``; raises when the board cannot be read."""
        ...


class ClosedStateReads(Protocol):
    """What the door reads of numbers off the open board: each one's closed state."""

    def __call__(self, repo: str, numbers: AbstractSet[str], /) -> dict[str, str]:
        """The state of each number that is no open issue; a number no read shows is left out."""
        ...


class ExpertLineReads(Protocol):
    """What the door reads of the experts a body names: each one's line count on main."""

    def __call__(self, repo: str, body: str, /) -> dict[str, int]:
        """Each named expert's line count; a file that cannot be read is left out."""
        ...


def closed_states(read: ClosedStateReads, repo: str, numbers: AbstractSet[str]) -> dict[str, str]:
    """The state of each dependency number off the open board (issue #3531).

    Nothing is read when no number is asked for.
    """
    if not numbers:
        return {}
    return read(repo, numbers)


def expert_lines(read: ExpertLineReads, repo: str, body: str) -> dict[str, int]:
    """The line count of each expert ``body`` names, as the caller's reader sees it (issue #3531)."""
    return read(repo, body)


def open_issues(read: OpenIssueReads, repo: str) -> list[BoardIssue]:
    """Every open issue of ``repo``, as the selector sees it; raises when unreadable.

    ``repo`` is a GitHub ``owner/name`` or ``local:<directory>``; the reader
    the caller chose decides how either is read.
    """
    return read(repo)
