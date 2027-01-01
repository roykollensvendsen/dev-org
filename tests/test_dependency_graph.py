"""The backlog's dependency graph: order, named circles and one-edge checks."""

from __future__ import annotations

import pytest

from dev_org.model.board.board import BoardIssue, read_slice
from dev_org.model.board.dependency_graph import (
    CircleError,
    DependencyGraph,
    circle_text,
    deliver,
    link,
    split,
)


def _issue(number: int, depends: tuple[int, ...] = (), epic: int | None = None) -> BoardIssue:
    lines = [f"Part of epic #{epic}", ""] if epic is not None else []
    lines += ["## Why", "", "Because.", "", "## Depends on", ""]
    lines += [f"- #{n}" for n in depends] or ["- nothing"]
    return BoardIssue(external_id=str(number), title=f"issue {number}", body="\n".join(lines))


def test_board_issues_give_edges_from_depends_on_and_epic_line() -> None:
    graph = DependencyGraph.from_issues([_issue(1), _issue(2, (1,), epic=9), _issue(9, epic=None)])
    assert graph.edges[2] == (1,)
    assert graph.edges[9] == (2,)
    assert graph.order() == (1, 2, 9)


def test_chain_orders_each_issue_after_what_it_waits_on() -> None:
    graph = DependencyGraph.from_edges({3: [2], 2: [1], 1: []})
    assert graph.order() == (1, 2, 3)
    assert graph.find_circle() is None
    assert graph.closing_circle(4, 3) is None
    assert graph.closing_circle(1, 3) == (1, 3, 2, 1)


def test_diamond_has_no_circle_and_a_valid_order() -> None:
    graph = DependencyGraph.from_edges({4: [2, 3], 2: [1], 3: [1]})
    order = graph.order()
    assert order.index(1) < order.index(2) < order.index(4)
    assert order.index(3) < order.index(4)
    assert graph.closing_circle(2, 3) is None
    assert graph.closing_circle(1, 4) in {(1, 4, 2, 1), (1, 4, 3, 1)}


def test_self_link_is_a_circle() -> None:
    assert DependencyGraph.from_edges({}).closing_circle(5, 5) == (5, 5)
    graph = DependencyGraph.from_edges({5: [5]})
    assert graph.find_circle() == (5, 5)
    with pytest.raises(CircleError, match="#5 -> #5"):
        graph.order()


def test_three_issue_circle_is_named() -> None:
    graph = DependencyGraph.from_edges({1: [2], 2: [3], 3: [1]})
    assert graph.find_circle() == (1, 2, 3, 1)
    assert circle_text((1, 2, 3, 1)) == "#1 -> #2 -> #3 -> #1"
    with pytest.raises(CircleError) as caught:
        graph.order()
    assert caught.value.circle == (1, 2, 3, 1)
    open_chain = DependencyGraph.from_edges({1: [2], 2: [3]})
    assert open_chain.closing_circle(3, 1) == (3, 1, 2, 3)


def test_read_slice_finds_a_circle_through_the_board_graph() -> None:
    peers = [_issue(1, (2,)), _issue(2, (3,)), _issue(3, (1,)), _issue(4, (1,))]

    def codes(issue: BoardIssue) -> set[str]:
        return {fault.code for fault in read_slice(issue, peers).faults}

    assert "circle" in codes(peers[2])
    assert "circle" not in codes(peers[3])


def test_link_adds_an_arrow_and_refuses_a_circle_by_name() -> None:
    graph = link(DependencyGraph.from_edges({2: [1], 1: []}), 3, 2)
    assert graph.edges[3] == (2,)
    with pytest.raises(CircleError, match=r"#1 -> #3 -> #2 -> #1"):
        link(graph, 1, 3)


def test_split_makes_the_issue_wait_on_its_parts_and_refuses_a_circle() -> None:
    graph = split(DependencyGraph.from_edges({1: [], 5: [1]}), 1, (6, 7))
    assert graph.edges[1] == (6, 7)
    with pytest.raises(CircleError, match=r"#1 -> #5 -> #1"):
        split(graph, 1, (5,))


def test_deliver_takes_the_arrows_to_and_from_the_issue_away() -> None:
    graph = deliver(DependencyGraph.from_edges({3: [2], 2: [1], 1: []}), 2)
    assert dict(graph.edges) == {3: (), 1: ()}
