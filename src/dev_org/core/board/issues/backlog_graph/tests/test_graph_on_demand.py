"""``dev-org graph`` draws exactly the open issues and their arrows (BOARD-R50, issue #6223).

The backlog lives in a store made fresh for each test, and the board is a
stand-in that records every call and refuses it, so the command reads the
stored copy and never reaches GitHub. The status checks are the real ones.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from dev_org import cli
from dev_org.entries.commands import status as status_module
from dev_org.foundation.state.models import BacklogTask
from dev_org.foundation.state.store import InMemoryStore

if TYPE_CHECKING:
    import pytest

    from dev_org.model.board.board import BoardIssue

_AT = datetime(2026, 12, 31, 9, 0, tzinfo=UTC)


def _task(
    number: int, *, waits: tuple[int, ...] = (), status: str = "open", labels: tuple[str, ...] = ()
) -> BacklogTask:
    return BacklogTask(
        id=f"t-GH-{number}",
        title=f"task {number}",
        status=status,
        dependencies=[f"t-GH-{n}" for n in waits],
        labels=list(labels),
        author="dev-org",
        tracker_numbers={"github": number},
    )


def _backlog(*tasks: BacklogTask) -> InMemoryStore:
    store = InMemoryStore()
    for task in tasks:
        store.save_backlog_task(task, by="dev-org", at=_AT)
    return store


class _Board:
    """GitHub's board as a stand-in: every call is counted, and refused."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, repo: str) -> list[BoardIssue]:
        self.calls.append(repo)
        refusal = "GitHub is not reached in this test"
        raise RuntimeError(refusal)


def _draw(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], store: InMemoryStore
) -> dict[str, Any]:
    """Run ``dev-org graph --json`` on the store alone, and return its document."""
    board = _Board()
    monkeypatch.setattr(status_module, "_board", board)
    monkeypatch.setattr(status_module, "_store", lambda: store)
    monkeypatch.setattr(status_module, "_now", lambda: _AT)
    monkeypatch.setenv("NO_COLOR", "1")
    assert cli.main(["graph", "--json"]) == 0
    assert len(board.calls) == 1
    document: dict[str, Any] = json.loads(capsys.readouterr().out)
    return document


def _arrows(document: dict[str, Any]) -> list[tuple[int, int]]:
    return [(row["issue"], target) for row in document["issues"] for target in row["waits_on"]]


def test_three_open_issues_are_drawn_with_the_one_arrow_between_them(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Three open issues, 12 waiting for 11: three nodes, one arrow from 12 to 11."""
    document = _draw(monkeypatch, capsys, _backlog(_task(10), _task(11), _task(12, waits=(11,))))
    assert sorted(row["issue"] for row in document["issues"]) == [10, 11, 12]
    assert _arrows(document) == [(12, 11)]


def test_a_closed_issue_and_an_epic_are_not_drawn_as_waiting_nodes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A closed issue and an open epic in the same backlog leave the graph."""
    store = _backlog(
        _task(10),
        _task(11),
        _task(12, waits=(11,)),
        _task(13, status="closed"),
        _task(14, labels=("type:epic",)),
    )
    document = _draw(monkeypatch, capsys, store)
    assert sorted(row["issue"] for row in document["issues"]) == [10, 11, 12]
    assert {row["state"] for row in document["issues"]} <= {"waiting", "in work", "problem"}
    assert _arrows(document) == [(12, 11)]


def test_the_graph_is_read_from_the_store_and_github_is_never_reached(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The board refuses its only call, and the document says it came from the store."""
    document = _draw(monkeypatch, capsys, _backlog(_task(10), _task(11), _task(12, waits=(11,))))
    assert document["source"] == "store"
