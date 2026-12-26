"""``dev-org backlog diff`` names each open issue whose stored task differs (issue #4558)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from dev_org import board_wiring, cli
from dev_org.commands import durable_store
from dev_org.core.board import BoardIssue
from dev_org.state.models import BacklogTask
from dev_org.state.store import InMemoryStore

ISSUES = [
    BoardIssue("5", "Agrees", frozenset({"prio:2"}), body="Five."),
    BoardIssue("6", "New title", frozenset({"prio:2", "ready"}), body="Six."),
    BoardIssue("7", "Never stored"),
]


def _task(number: int, title: str, text: str) -> BacklogTask:
    return BacklogTask(
        id=f"t-GH-{number}",
        title=title,
        text=text,
        priority="P1",
        labels=["prio:2"],
        author="roy",
        tracker_numbers={"github": number},
    )


@pytest.fixture(autouse=True)
def board(monkeypatch: pytest.MonkeyPatch) -> list[BoardIssue]:
    """A board with three open issues, and a store that holds the first two."""
    store = InMemoryStore()
    for task in (_task(5, "Agrees", "Five."), _task(6, "Old title", "Six.")):
        store.save_backlog_task(task, by="test", at=datetime(2026, 12, 26, tzinfo=UTC))
    issues = list(ISSUES)
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda _repo: issues)
    monkeypatch.setattr(durable_store, "open_store", lambda **_kwargs: store)
    return issues


def test_diff_lists_each_issue_that_differs_and_says_so_when_none_does(
    board: list[BoardIssue], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["backlog", "diff"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "#6 differs in title, labels: New title",
        "#7 has no stored task: Never stored",
    ]
    del board[1:]
    assert cli.main(["backlog", "diff"]) == 0
    assert capsys.readouterr().out == "nothing differs: 1 open issues compared with their stored tasks\n"


def test_json_prints_the_same_as_one_document_with_both_counts(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["backlog", "diff", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "schema": "dev-org.task-diff.v1",
        "compared": 3,
        "differ": 2,
        "issues": [
            {"issue": 6, "title": "New title", "stored": True, "fields": ["title", "labels"]},
            {"issue": 7, "title": "Never stored", "stored": False, "fields": []},
        ],
    }


def test_an_unreachable_store_exits_3_and_never_says_that_nothing_differs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(durable_store, "open_store", lambda **_kwargs: None)
    assert cli.main(["backlog", "diff"]) == 3
    assert "the log cannot be read" in capsys.readouterr().err
    assert cli.main(["backlog", "diff", "--json"]) == 3
    printed = capsys.readouterr()
    assert printed.out == ""
    assert json.loads(printed.err)


def test_an_unreadable_board_exits_3(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def down(_repo: str) -> list[BoardIssue]:
        msg = "GitHub is down"
        raise RuntimeError(msg)

    monkeypatch.setattr(board_wiring, "fetch_open_issues", down)
    assert cli.main(["backlog", "diff"]) == 3
    assert "the board cannot be read" in capsys.readouterr().err
