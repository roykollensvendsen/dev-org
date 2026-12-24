"""The milestone read a board adapter offers (BOARD-R26, issue #3550).

The core defines what the iteration report needs from a board (ADR-DEV-043):
the issues of one milestone. The GitHub adapter and the local file board fit
it, and the board contract ``gateway@1`` names this same protocol.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class MilestoneBoard(Protocol):
    """A board that lists the issues of one milestone."""

    def milestone_issues(self, title: str) -> list[dict[str, object]]:
        """Each issue of the milestone ``title`` as ``number``, ``state`` and ``state_reason``.

        ``state`` is ``open`` or ``closed``; an unknown title gives an empty list.
        """
        ...
