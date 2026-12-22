"""The status and graph views, and settling a dead attempt, use only the records they need (issue #2956)."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.attempts import settle
from dev_org.commands import status as status_module
from dev_org.core.board import BoardIssue
from dev_org.state.models import Attempt, Event, Task
from dev_org.state.store import InMemoryStore

if TYPE_CHECKING:
    from collections.abc import Mapping

    import pytest

ROOT = Path(__file__).resolve().parent.parent

#: The files that draw the two views and settle a dead attempt.
SOURCES = (
    "src/dev_org/attempts/settle.py",
    "src/dev_org/commands/status/gather.py",
    "src/dev_org/commands/graph.py",
    "src/dev_org/commands/graph_detail.py",
)

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


class _EndingsOnly:
    """A store with the two writes an ending needs, and no more."""

    def __init__(self) -> None:
        """Start with nothing stored."""
        self.attempts: dict[str, Attempt] = {}
        self.events: list[Event] = []

    def save_attempt(self, attempt: Attempt) -> None:
        """Keep the attempt, replacing an older version."""
        self.attempts[attempt.id] = attempt

    def append_event(self, event: Event) -> None:
        """Add the event to the log."""
        self.events.append(event)


def _attempt(number: int, *, started: timedelta) -> Attempt:
    """One running attempt at an issue, started that long before now."""
    return Attempt(id=f"a-{number}", task_id=f"t-GH-{number}", started_at=NOW - started)


def test_settling_a_dead_attempt_needs_only_attempts_and_events() -> None:
    """An attempt past its claim is stored as failed, with one event that says why."""
    store = _EndingsOnly()
    dead = _attempt(3, started=timedelta(hours=30))

    ended = settle.settle_dead_attempt(store, dead, now=NOW, answers=False)

    assert (ended.status, ended.ended_at) == ("failed", NOW)
    # A write that fails is passed over in silence, so look at what was stored.
    assert store.attempts == {"a-3": ended}
    assert [(e.event_type, e.attempt_id, e.payload["reason"]) for e in store.events] == [
        ("attempt.died", "a-3", settle.DIED_NO_ENDING)
    ]

    alive = _attempt(4, started=timedelta(minutes=10))
    assert settle.settle_dead_attempt(store, alive, now=NOW, answers=True) is alive
    assert list(store.attempts) == ["a-3"]


class _ViewsOnly(_EndingsOnly):
    """A store with the issues, attempts, events and kept graph the views use, and no more."""

    def __init__(self, tasks: list[Task]) -> None:
        """Start with these issues, kept as tasks, and nothing else."""
        super().__init__()
        self.tasks = tasks
        self.edges: dict[int, tuple[int, ...]] = {}

    def all_tasks(self) -> list[Task]:
        """Every issue, as a task."""
        return list(self.tasks)

    def attempts_for_task(self, task_id: str) -> list[Attempt]:
        """The attempts of one task, oldest first."""
        found = [a for a in self.attempts.values() if a.task_id == task_id]
        return sorted(found, key=lambda a: a.started_at)

    def events_for_task(self, task_id: str) -> list[Event]:
        """The events of one task, in order."""
        return [e for e in self.events if e.task_id == task_id]

    def events_for_attempt(self, attempt_id: str) -> list[Event]:
        """The events of one attempt, in order."""
        return [e for e in self.events if e.attempt_id == attempt_id]

    def save_dependency_graph(self, edges: Mapping[int, tuple[int, ...]]) -> None:
        """Replace the kept graph."""
        self.edges = dict(edges)

    def load_dependency_graph(self) -> dict[int, tuple[int, ...]]:
        """The kept graph."""
        return dict(self.edges)


#: Issue 1 merged today, 2 is running, 3 died long ago, and 4 waits on 2 and 3.
BOARD = [
    BoardIssue(
        external_id=str(number),
        title=f"Issue {number}",
        labels=frozenset({"ready"}),
        body="## Expected files\n\n- src/a.py\n",
    )
    for number in (2, 3, 4)
]


def _tasks() -> list[Task]:
    """The three issues that were ever tried, as the store keeps them."""
    return [
        Task(id=f"t-GH-{n}", organization_id="o-1", project_id="p-1", external_id=str(n), title=f"Issue {n}")
        for n in (1, 2, 3)
    ]


def _event(number: int, event_type: str, ago: timedelta, payload: dict[str, object]) -> Event:
    """One event of an issue's only attempt."""
    return Event(
        id=f"e-{number}-{event_type}",
        event_type=event_type,
        organization_id="o-1",
        project_id="p-1",
        task_id=f"t-GH-{number}",
        attempt_id=f"a-{number}",
        source="claude",
        occurred_at=NOW - ago,
        payload=payload,
    )


def _fill(store: _ViewsOnly | InMemoryStore) -> None:
    """Store the attempts, events and links of the board's story."""
    store.save_dependency_graph({4: (2, 3)})
    merged = _attempt(1, started=timedelta(minutes=50))
    ended = {"status": "completed", "ended_at": NOW - timedelta(minutes=20)}
    store.save_attempt(merged.model_copy(update=ended))
    store.append_event(_event(1, "pr.merged", timedelta(minutes=20), {"pr": 70}))
    store.save_attempt(_attempt(2, started=timedelta(minutes=10)))
    store.append_event(_event(2, "session.started", timedelta(minutes=10), {"lane": "a"}))
    store.append_event(_event(2, "pr.opened", timedelta(minutes=1), {"pr": 77}))
    store.save_attempt(_attempt(3, started=timedelta(hours=30)))
    store.append_event(_event(3, "session.started", timedelta(hours=30), {"lane": "b"}))


def _printed(
    store: _ViewsOnly | InMemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> dict[str, str]:
    """What each command prints when it reads this store."""
    monkeypatch.setattr(status_module, "_store", lambda: store)
    printed: dict[str, str] = {}
    for command in ("status", "status --json", "graph", "graph --detail 2", "graph --detail 4"):
        assert cli.main(command.split()) == 0, command
        printed[command] = capsys.readouterr().out
    return printed


def test_status_and_graph_need_only_issues_attempts_and_events(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Both commands print and store the same from the small store as from the in-memory one."""
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_board", lambda _repo: BOARD)
    narrow, whole = _ViewsOnly(_tasks()), InMemoryStore()
    for task in _tasks():
        whole.save_task(task)
    _fill(narrow)
    _fill(whole)

    printed = _printed(narrow, monkeypatch, capsys)

    assert printed == _printed(whole, monkeypatch, capsys)
    # The story reaches every kind of record, so equal output is not empty output.
    assert "1 merged" in printed["status"]
    assert "died, no ending recorded" in printed["status"]
    assert "waits on #2, #3" in printed["graph"]
    assert "attempt a-2 (running)" in printed["graph --detail 2"]
    assert "#77 open" in printed["graph --detail 2"]
    for number in (1, 2, 3):
        attempt, task_id = f"a-{number}", f"t-GH-{number}"
        assert narrow.attempts_for_task(task_id) == whole.attempts_for_task(task_id)
        assert [e.id for e in narrow.events_for_attempt(attempt)] == [
            e.id for e in whole.events_for_attempt(attempt)
        ]
    assert narrow.attempts["a-3"].status == "failed"


def _names_in(node: ast.AST) -> list[str]:
    """The names one piece of source code imports, reaches through a module, or uses."""
    if isinstance(node, ast.ImportFrom):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.Attribute):
        return [node.attr]
    return [node.id] if isinstance(node, ast.Name) else []


def _names_the_whole_store(source: str) -> bool:
    """Whether a source file names the whole ``Store`` anywhere in its code."""
    return any("Store" in _names_in(node) for node in ast.walk(ast.parse(source)))


def test_status_graph_and_settling_do_not_take_the_whole_store() -> None:
    """None of the four files names the contract for every kind of record."""
    for taken in (
        "from dev_org.state.store import Store as All",
        "from x import store\nstore.Store",
        "Store",
    ):
        assert _names_the_whole_store(taken), taken
    refused = [name for name in SOURCES if _names_the_whole_store((ROOT / name).read_text(encoding="utf-8"))]
    assert refused == []
