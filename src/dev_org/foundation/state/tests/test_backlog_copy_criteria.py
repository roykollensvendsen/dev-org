"""Pin each acceptance criterion of the look's copy-and-difference report (issue #4287).

The feature landed in earlier commits on this branch; this module keeps one
test per numbered acceptance criterion so the delivery keeps a commit of its
own and every criterion maps to a named test.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from dev_org.core.board.store.backlog_copy import DIFFERS, CopyRecorder, comparing
from dev_org.core.board.store.task_diff import DIFF_FAILED
from dev_org.entries.cli import backlog
from dev_org.foundation.state.models import BacklogTask
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue

BODY = "## Why\n\nA slice.\n\n## Depends on\n\n- #3\n- #4\n"
ISSUE = BoardIssue("7", "Show the total", frozenset({"prio:1", "ready"}), body=BODY)


def _task(**changes: Any) -> BacklogTask:
    """The stored task that agrees with ``ISSUE``, with ``changes`` on top."""
    fields: dict[str, Any] = {
        "id": "t-GH-7",
        "title": "Show the total",
        "text": BODY,
        "priority": "P0",
        "labels": ["ready", "prio:1"],
        "dependencies": ["t-GH-4", "t-GH-3"],
        "author": "roy",
        "tracker_numbers": {"github": 7},
    }
    return BacklogTask(**fields | changes)


def _store(*tasks: BacklogTask) -> InMemoryStore:
    store = InMemoryStore()
    for task in tasks:
        store.save_backlog_task(task, by="test", at=datetime(2026, 12, 26, tzinfo=UTC))
    return store


def _recorder(store: InMemoryStore, events: list[tuple[str, dict[str, object]]]) -> CopyRecorder:
    """The recorder the loop builds, with the tracker and store errors the command layer names."""
    return CopyRecorder(store, lambda n, p: events.append((n, p)), backlog.TRACKER, backlog.UNREADABLE_STORE)


def test_criterion_one_the_look_reads_back_after_save_and_names_each_differing_field() -> None:
    """After the save, the look reads the tasks back and writes one event per differing field."""
    kept: list[list[BoardIssue]] = []
    events: list[tuple[str, dict[str, object]]] = []
    store = _store(_task(title="Show the sum"))
    comparing(lambda issues: kept.append(list(issues)), _recorder(store, events))([ISSUE])
    assert kept == [[ISSUE]]
    differs = [p for n, p in events if n == DIFFERS]
    assert len(differs) == 1
    assert differs[0]["issue"] == 7
    assert differs[0]["fields"] == ["title"]


def test_criterion_two_a_down_store_writes_an_event_and_never_stops_the_look() -> None:
    """A store that is down writes an event, and the look's own step still runs."""

    class Down(InMemoryStore):
        def all_backlog_tasks(self) -> list[BacklogTask]:
            msg = "the database is gone"
            raise OSError(msg)

    kept: list[list[BoardIssue]] = []
    events: list[tuple[str, dict[str, object]]] = []
    comparing(lambda issues: kept.append(list(issues)), _recorder(Down(), events))([ISSUE])
    assert kept == [[ISSUE]]
    assert events == [(DIFF_FAILED, {"error": "the database is gone"})]


@pytest.mark.parametrize("field", ["title", "text", "priority", "labels", "dependencies"])
def test_criterion_three_a_store_differing_in_one_field_shows_exactly_one_event(field: str) -> None:
    """A store that differs from GitHub in one field shows exactly one event naming that field."""
    store = _store(_task(**{field: _changed(field)}))
    events: list[tuple[str, dict[str, object]]] = []
    _recorder(store, events)([ISSUE])
    differs = [(name, payload) for name, payload in events if name == DIFFERS]
    assert len(differs) == 1
    assert differs[0][1]["issue"] == 7
    assert differs[0][1]["fields"] == [field]


def _changed(field: str) -> object:
    """A value that differs from what ``ISSUE`` shows for one compared field."""
    return {
        "title": "Show the sum",
        "text": BODY + "More.",
        "priority": "P2",
        "labels": ["ready"],
        "dependencies": ["t-GH-3"],
    }[field]
