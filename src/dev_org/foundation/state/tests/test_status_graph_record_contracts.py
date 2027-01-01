"""The status and graph pages work on a store that keeps no dependency graph (issue #2974).

``test_narrow_store_status.py`` runs the pages on a small store that also keeps
the graph. The store here offers task, attempt and event operations only, so a
page that reached for the kept graph, or any other record, would fail.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.entries.commands import status as status_module
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import GraphStore, InMemoryStore
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    import pytest

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)

#: Issue 2 is running, 3 died long ago, and 4 was never tried.
BOARD = [
    BoardIssue(
        external_id=str(number),
        title=f"Issue {number}",
        labels=frozenset({"ready"}),
        body="## Expected files\n\n- src/a.py\n",
    )
    for number in (2, 3, 4)
]

COMMANDS = ("status", "status --json", "graph", "graph --json", "graph --detail 2", "graph --detail 3")


class _WorkOnly:
    """Offers the task, attempt and event operations the pages use, and nothing else."""

    def __init__(self, full: InMemoryStore) -> None:
        self._full = full

    def all_tasks(self) -> list[Task]:
        return self._full.all_tasks()

    def attempts_for_task(self, task_id: str) -> list[Attempt]:
        return self._full.attempts_for_task(task_id)

    def save_attempt(self, attempt: Attempt) -> None:
        self._full.save_attempt(attempt)

    def events_for_task(self, task_id: str) -> list[Event]:
        return self._full.events_for_task(task_id)

    def events_for_attempt(self, attempt_id: str) -> list[Event]:
        return self._full.events_for_attempt(attempt_id)

    def append_event(self, event: Event) -> None:
        self._full.append_event(event)


def _filled() -> InMemoryStore:
    """A store holding one running attempt and one that died without an ending."""
    store = InMemoryStore()
    for number, ago in ((2, timedelta(minutes=10)), (3, timedelta(hours=30))):
        task_id, attempt_id = f"t-GH-{number}", f"a-{number}"
        store.save_task(
            Task(
                id=task_id,
                organization_id="o-1",
                project_id="p-1",
                external_id=str(number),
                title=f"Issue {number}",
            )
        )
        store.save_attempt(Attempt(id=attempt_id, task_id=task_id, started_at=NOW - ago))
        store.append_event(
            Event(
                id=f"e-{number}",
                event_type="session.started",
                organization_id="o-1",
                project_id="p-1",
                task_id=task_id,
                attempt_id=attempt_id,
                source="claude",
                occurred_at=NOW - ago,
            )
        )
    return store


def _printed(
    store: _WorkOnly | InMemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> dict[str, str]:
    """What each command prints when it reads this store."""
    monkeypatch.setattr(status_module, "_store", lambda: store)
    printed: dict[str, str] = {}
    for command in COMMANDS:
        assert cli.main(command.split()) == 0, command
        printed[command] = capsys.readouterr().out
    return printed


def test_status_and_graph_pages_need_no_kept_graph(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Both pages answer the same from tasks, attempts and events as from the in-memory store."""
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_board", lambda _repo: BOARD)
    behind, whole = _filled(), _filled()
    narrow = _WorkOnly(behind)
    assert not isinstance(narrow, GraphStore)

    printed = _printed(narrow, monkeypatch, capsys)

    assert printed == _printed(whole, monkeypatch, capsys)
    # The records reach the pages, so equal output is not empty output.
    assert "died, no ending recorded" in printed["status"]
    assert "#2 in work" in printed["graph"]
    assert "attempt a-2 (running)" in printed["graph --detail 2"]
    # Reading the pages wrote the same ending through either store.
    assert behind.attempts == whole.attempts
    assert behind.attempts["a-3"].status == "failed"
    assert [e.id for e in behind.events] == [e.id for e in whole.events] == ["e-2", "e-3", "ev-died-a-3"]
