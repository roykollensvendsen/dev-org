"""The report of where the stored tasks and GitHub differ, and its command (issue #4476)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from dev_org import cli
from dev_org.entries.cli import durable_store
from dev_org.foundation.archive.backlog.drift import SCHEMA, TaskDrift, drift
from dev_org.foundation.archive.backlog.fill import StoredIssue, task_for
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue
from dev_org.service.hosts import board_wiring

AT = datetime(2027, 1, 2, tzinfo=UTC)

AGREES = StoredIssue(number=5, title="Agrees", text="Five.", labels=("prio:2",))
RENAMED = StoredIssue(number=6, title="New title", text="Six.", labels=("prio:2",))
ONLY_ON_GITHUB = StoredIssue(number=7, title="Never stored")


def _store(*issues: StoredIssue, status: str = "open") -> InMemoryStore:
    """A store holding each issue's task, with the given status."""
    store = InMemoryStore()
    for issue in issues:
        task = task_for(issue).model_copy(update={"status": status})
        store.save_backlog_task(task, by="test", at=AT)
    return store


def test_drift_names_missing_tasks_and_differing_fields() -> None:
    store = _store(AGREES, StoredIssue(number=6, title="Old title", text="Six.", labels=("prio:2",)))
    store.save_backlog_task(task_for(StoredIssue(number=8, title="Only stored")), by="test", at=AT)

    found = drift([AGREES, RENAMED, ONLY_ON_GITHUB], store)

    assert found.tasks == (
        TaskDrift(6, "both", ("title",)),
        TaskDrift(7, "github"),
        TaskDrift(8, "store"),
    )
    assert found.differs
    assert found.lines() == [
        "#6 differs in title",
        "#7 is open on GitHub but has no stored task",
        "#8 is stored as open but is not open on GitHub",
    ]


def test_history_tasks_are_not_drift() -> None:
    store = _store(AGREES)
    for number in (1, 2):
        closed = task_for(StoredIssue(number=number, title="Closed long ago"))
        store.save_backlog_task(closed.model_copy(update={"status": "closed"}), by="test", at=AT)

    found = drift([AGREES], store)

    assert not found.differs
    assert found.lines() == ["no difference: 1 open issues agree with the stored tasks"]


@pytest.fixture
def board(monkeypatch: pytest.MonkeyPatch) -> list[BoardIssue]:
    """An open issue on the board and a store that holds it alike."""
    issues = [BoardIssue("5", "Agrees", frozenset({"prio:2"}), body="Five.")]
    store = _store(AGREES)
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda _repo: issues)
    monkeypatch.setattr(durable_store, "open_store", lambda **_kwargs: store)
    return issues


def test_backlog_differences_command_exit_codes(
    board: list[BoardIssue], capsys: pytest.CaptureFixture[str]
) -> None:
    issues = board
    assert cli.main(["backlog", "differences"]) == 0
    assert "no difference" in capsys.readouterr().out

    issues.append(BoardIssue("7", "Never stored"))
    assert cli.main(["backlog", "differences"]) == 1
    assert "#7 is open on GitHub but has no stored task" in capsys.readouterr().out

    assert cli.main(["backlog", "differences", "--json"]) == 1
    document = json.loads(capsys.readouterr().out)
    assert document == {
        "schema": SCHEMA,
        "read": 2,
        "differ": 1,
        "tasks": [{"issue": 7, "side": "github", "fields": []}],
    }
    assert SCHEMA == "dev-org.backlog-drift.v1"
