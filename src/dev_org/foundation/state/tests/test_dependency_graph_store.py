"""The dependency graph is kept in the store across restarts (issue #1249).

The store owns the backlog's dependency graph and the board only proposes
changes to it: a look takes in the links that keep the graph free of
circles, and refuses, keeps the graph as it was, and reports a link that
would close one. Both the in-memory and the PostgreSQL store are tested;
the PostgreSQL half is skipped when no database is reachable.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

import _pg
import psycopg
import pytest

from dev_org.foundation.state import PostgresStore
from dev_org.foundation.state.store import GraphStore, InMemoryStore
from dev_org.model.board.board import BoardIssue
from dev_org.model.board.dependency_graph import CIRCLE_REFUSED, DependencyGraph, GraphKeeper
from dev_org.service.hosts import board_wiring

#: A store and a way to open it again as a new process would.
Opened = tuple[GraphStore, Callable[[], GraphStore]]


def _issue(number: int, *depends: int) -> BoardIssue:
    """An open slice whose body waits on ``depends``."""
    lines = "\n".join(f"- #{n}" for n in depends) or "None"
    body = f"## Why\n\nA slice.\n\n## Depends on\n\n{lines}\n"
    return BoardIssue(external_id=str(number), title=f"slice {number}", body=body, labels=frozenset())


@pytest.fixture(params=["memory", "postgres"])
def opened(request: pytest.FixtureRequest, pg_test_dsn: str | None) -> Iterator[Opened]:
    """A fresh store, and how to open the same durable state again."""
    if request.param == "memory":
        store = InMemoryStore()
        yield store, lambda: store
        return
    if pg_test_dsn is None:
        pytest.skip("PostgreSQL is not reachable; skipping the real-store evidence")
    conn = psycopg.connect(pg_test_dsn)
    others: list[psycopg.Connection] = []
    try:
        pg = PostgresStore(conn)
        _pg.wipe_connection(conn, expected=_pg.dbname_of(pg_test_dsn))

        def reopen() -> GraphStore:
            other = psycopg.connect(pg_test_dsn)
            others.append(other)
            return PostgresStore(other, read_only=True)

        yield pg, reopen
    finally:
        for other in others:
            other.close()
        conn.close()


def _keeper(store: GraphStore) -> tuple[GraphKeeper, list[tuple[str, dict[str, object]]]]:
    events: list[tuple[str, dict[str, object]]] = []
    return GraphKeeper(store, lambda name, payload: events.append((name, payload))), events


def test_a_restart_reads_the_kept_graph_without_the_board(opened: Opened) -> None:
    store, reopen = opened
    keeper, _ = _keeper(store)
    keeper([_issue(1), _issue(2, 1), _issue(3, 1, 2)])

    later = reopen()

    assert later.load_dependency_graph() == {1: (), 2: (1,), 3: (1, 2)}
    assert DependencyGraph.from_edges(later.load_dependency_graph()).order() == (1, 2, 3)


def test_a_new_link_on_the_board_is_taken_in(opened: Opened) -> None:
    store, reopen = opened
    keeper, events = _keeper(store)
    keeper([_issue(1), _issue(2)])

    keeper([_issue(1), _issue(2, 1)])

    assert reopen().load_dependency_graph()[2] == (1,)
    assert events == []


def test_a_link_that_would_close_a_circle_is_refused_and_named(opened: Opened) -> None:
    store, reopen = opened
    keeper, events = _keeper(store)
    keeper([_issue(1), _issue(2, 1), _issue(3, 2)])

    keeper([_issue(1, 3), _issue(2, 1), _issue(3, 2)])

    assert reopen().load_dependency_graph() == {1: (), 2: (1,), 3: (2,)}
    assert events == [(CIRCLE_REFUSED, {"source": 1, "target": 3, "circle": "#1 -> #3 -> #2 -> #1"})]


def test_a_dropped_link_is_taken_out(opened: Opened) -> None:
    store, reopen = opened
    keeper, _ = _keeper(store)
    keeper([_issue(1), _issue(2, 1)])

    keeper([_issue(1), _issue(2)])

    assert reopen().load_dependency_graph() == {1: (), 2: ()}


def _closed(states: dict[int, str]) -> Callable[[frozenset[int]], frozenset[int]]:
    """The delivered reader over these closed states: only ``completed`` counts."""
    return lambda numbers: frozenset(n for n in numbers if states.get(n) == "completed")


def test_an_issue_closed_as_completed_leaves_the_stored_graph(opened: Opened) -> None:
    store, reopen = opened
    keeper = GraphKeeper(store, lambda *_: None, _closed({1: "completed"}))
    keeper([_issue(1), _issue(2, 1)])

    keeper([_issue(2, 1)])

    assert reopen().load_dependency_graph() == {2: ()}


def test_an_issue_not_planned_or_unreadable_keeps_its_arrows(opened: Opened) -> None:
    store, reopen = opened
    keeper = GraphKeeper(store, lambda *_: None, _closed({1: "not_planned"}))
    keeper([_issue(1), _issue(2, 1), _issue(3, 4)])

    keeper([_issue(2, 1), _issue(3, 4)])

    assert reopen().load_dependency_graph() == {1: (), 2: (1,), 3: (4,)}


def test_the_loop_reads_only_completed_issues_as_delivered(monkeypatch: pytest.MonkeyPatch) -> None:
    states = {"1": "completed", "2": "not_planned"}
    monkeypatch.setattr(board_wiring, "closed_states_reader", lambda: lambda *_: states)
    assert board_wiring.delivered_reader("o/r")(frozenset({1, 2, 3})) == frozenset({1})
