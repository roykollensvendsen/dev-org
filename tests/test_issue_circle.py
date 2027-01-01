"""The circle walk over issue numbers, on its own (issue #4999)."""

from __future__ import annotations

from dataclasses import dataclass

from dev_org.model.board.issue_circle import closing_circle, issue_edges


@dataclass
class _Issue:
    external_id: str
    body: str


def test_closing_circle_names_the_circle_a_new_wait_would_close() -> None:
    edges = {1: [2], 2: [3], 3: []}
    assert closing_circle(edges, 3, 1) == (3, 1, 2, 3)
    assert closing_circle(edges, 1, 3) is None
    assert closing_circle(edges, 4, 4) == (4, 4)


def test_issue_edges_reads_depends_on_and_epic_parts() -> None:
    issues = [
        _Issue("10", "Part of epic #9\n\n## Depends on\n\n- #11\n"),
        _Issue("11", "## Depends on\n\n- nothing\n"),
        _Issue("x", "## Depends on\n\n- #10\n"),
    ]
    edges = issue_edges(issues)
    assert edges[10] == [11]
    assert edges[9] == [10]
    assert "x" not in edges
