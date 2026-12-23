"""The front door the status and health commands read the board through (issue #3519).

A command may not reach an adapter (epic #3322). This door takes the board
reader the caller chose (ADR-DEV-012), the service's GitHub or local board,
and returns what ``dev-org status`` and ``dev-org health`` read of it: every
open issue as the selector sees it. It knows only the contract of a reader,
never which board stands behind it. A failure to read is the caller's to
name, because each view says it in its own words.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from dev_org.core.board import BoardIssue


class OpenIssueReads(Protocol):
    """What the door reads of a board: every open issue of one repository."""

    def __call__(self, repo: str, /) -> list[BoardIssue]:
        """Every open issue of ``repo``; raises when the board cannot be read."""
        ...


def open_issues(read: OpenIssueReads, repo: str) -> list[BoardIssue]:
    """Every open issue of ``repo``, as the selector sees it; raises when unreadable.

    ``repo`` is a GitHub ``owner/name`` or ``local:<directory>``; the reader
    the caller chose decides how either is read.
    """
    return read(repo)
