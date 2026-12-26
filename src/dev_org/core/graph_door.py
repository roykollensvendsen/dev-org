"""The one door the graph commands reach the core through (issue #4044, epic #3322).

``dev-org graph`` and its detail card draw the backlog as a graph of
dependencies. They read the dependency graph and the board only through the
names this door offers, so the core can move those parts without reaching
into the commands. It holds no logic of its own: each name is the core's own
object, handed on unchanged.
"""

from __future__ import annotations

from dev_org.core.board import BoardIssue, eligible
from dev_org.core.dependency_graph import DependencyGraph, circle_text
from dev_org.core.stored_board import STORED_NOTICE, open_issues, stored_edges

__all__ = [
    "STORED_NOTICE",
    "BoardIssue",
    "DependencyGraph",
    "circle_text",
    "eligible",
    "open_issues",
    "stored_edges",
]
