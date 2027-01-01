"""The one door the graph commands reach the core through (issue #4044, epic #3322).

``dev-org graph`` and its detail card draw the backlog as a graph of
dependencies. They read the dependency graph and the board's issue record
only through the names this door offers, so the core can move those parts
without reaching into the commands. It holds no logic of its own: each name
is the core's own object, handed on unchanged.

The stored copy of the tasks, read when the board is down, belongs to a
later domain (ADR-DEV-047), so the command takes it from
``stored_board_wiring`` in the service layer instead (issue #6438).
"""

from __future__ import annotations

from dev_org.model.board.board import BoardIssue, eligible
from dev_org.model.board.dependency_graph import DependencyGraph, circle_text

__all__ = [
    "BoardIssue",
    "DependencyGraph",
    "circle_text",
    "eligible",
]
