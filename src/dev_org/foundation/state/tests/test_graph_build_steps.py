"""What the dependency graph of the open issues is made of, path by path.

``build`` gathers the facts ``dev-org graph`` draws. Each test gives it one
kind of board and compares the whole answer, so the issues, the links between
them and the order of both are pinned. The status view's classifier is
replaced by one that names each issue's state.
"""

from __future__ import annotations

import ast
import pathlib
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.entries.commands import graph as graph_module
from dev_org.entries.commands import status as status_module
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from dev_org.foundation.state.store import Store

#: The status state of each stand-in issue; any other issue is ready.
_STATUS = {"1": "done", "2": "running", "4": "failed"}


@pytest.fixture(autouse=True)
def _named_states(monkeypatch: pytest.MonkeyPatch) -> None:
    def classify(given: list[BoardIssue], _store: object, *, now: datetime) -> dict[str, list[object]]:
        del now
        return {"next": [(issue, None, _STATUS.get(issue.external_id, "ready")) for issue in given]}

    monkeypatch.setattr(status_module, "_classify", classify)
    monkeypatch.setattr(status_module, "_now", lambda: datetime(2026, 12, 17, 9, 0, tzinfo=UTC))


def _issue(number: int | str, *waits_on: int) -> BoardIssue:
    items = "".join(f"- #{n}\n" for n in waits_on)
    body = f"## Depends on\n\n{items}" if items else ""
    return BoardIssue(external_id=str(number), title=f"issue {number}", body=body)


def _store(edges: dict[int, tuple[int, ...]]) -> InMemoryStore:
    store = InMemoryStore()
    store.save_dependency_graph(edges)
    return store


def _row(number: int, state: str, *waits_on: int) -> dict[str, Any]:
    return {"issue": number, "title": f"issue {number}", "state": state, "waits_on": list(waits_on)}


@pytest.mark.parametrize("store", [None, InMemoryStore()])
def test_no_open_issue_gives_an_empty_graph(store: Store | None) -> None:
    assert graph_module.build([], store) == {"issues": [], "circles": []}


def test_each_issue_comes_after_what_it_waits_on() -> None:
    issues = [_issue(n) for n in (4, 3, 2, 1)]
    facts = graph_module.build(issues, _store({1: (3, 2), 3: (4,)}))
    assert facts == {
        "issues": [
            _row(4, "problem"),
            _row(3, "waiting", 4),
            _row(2, "in work"),
            _row(1, "delivered", 3, 2),
        ],
        "circles": [],
    }


@pytest.mark.parametrize("store", [None, object()])
def test_without_a_kept_graph_the_boards_plain_links_are_not_drawn(store: object) -> None:
    facts = graph_module.build([_issue(3, 2), _issue(2)], cast("Store | None", store))
    assert facts == {"issues": [_row(2, "in work"), _row(3, "waiting")], "circles": []}


def test_a_link_to_an_issue_that_is_not_open_is_named_but_not_followed() -> None:
    facts = graph_module.build([_issue(1), _issue(2)], _store({1: (9,), 9: (2,)}))
    assert facts == {"issues": [_row(1, "delivered", 9), _row(2, "in work")], "circles": []}


def test_an_issue_without_a_number_is_left_out() -> None:
    facts = graph_module.build([_issue("draft"), _issue(3)], None)
    assert facts == {"issues": [_row(3, "waiting")], "circles": []}


def test_a_kept_circle_marks_its_members_and_repeats_no_link() -> None:
    issues = [_issue(n) for n in (3, 5, 6)]
    facts = graph_module.build(issues, _store({3: (5,), 5: (6,), 6: (5,)}))
    assert facts == {
        "issues": [_row(6, "circle", 5), _row(5, "circle", 6), _row(3, "waiting", 5)],
        "circles": [{"members": [5, 6, 5], "text": "#5 -> #6 -> #5"}],
    }


def test_a_circle_only_the_board_has_adds_its_links_after_the_kept_ones() -> None:
    issues = [_issue(3), _issue(5, 6), _issue(6, 5)]
    facts = graph_module.build(issues, _store({5: (3,)}))
    assert facts == {
        "issues": [_row(3, "waiting"), _row(6, "circle", 5), _row(5, "circle", 3, 6)],
        "circles": [{"members": [5, 6, 5], "text": "#5 -> #6 -> #5"}],
    }


def test_kept_circles_come_before_the_boards() -> None:
    issues = [_issue(3, 4), _issue(4, 3), _issue(7), _issue(8)]
    facts = graph_module.build(issues, _store({8: (7,), 7: (8,)}))
    assert facts == {
        "issues": [
            _row(4, "circle", 3),
            _row(3, "circle", 4),
            _row(8, "circle", 7),
            _row(7, "circle", 8),
        ],
        "circles": [
            {"members": [8, 7, 8], "text": "#8 -> #7 -> #8"},
            {"members": [3, 4, 3], "text": "#3 -> #4 -> #3"},
        ],
    }


def test_a_circle_through_an_issue_that_is_not_open_marks_only_the_open_one() -> None:
    facts = graph_module.build([_issue(5)], _store({5: (9,), 9: (5,)}))
    assert facts == {
        "issues": [_row(5, "circle", 9)],
        "circles": [{"members": [5, 9, 5], "text": "#5 -> #9 -> #5"}],
    }


def test_an_issue_that_waits_on_itself_is_a_circle_of_one() -> None:
    facts = graph_module.build([_issue(5)], _store({5: (5,)}))
    assert facts == {
        "issues": [_row(5, "circle", 5)],
        "circles": [{"members": [5, 5], "text": "#5 -> #5"}],
    }


def test_no_function_behind_the_graph_command_passes_complexity_ten() -> None:
    tree = ast.parse(pathlib.Path(graph_module.__file__).read_text(encoding="utf-8"))
    functions = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]

    assert "build" in {node.name for node in functions}
    assert [(node.name, complexity(node)) for node in functions if complexity(node) > 10] == []
