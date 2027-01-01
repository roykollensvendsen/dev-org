"""The look reads the stored tasks back and reports each difference from GitHub (issue #4467).

Epic #4283 step 2: the store is filled from GitHub at each look (issue #4439),
and this slice reports every difference between what was saved and what GitHub
gave, so the store is shown to hold the same day after day. Each difference is
one ``backlog.differs`` event that names the issue and the field, and a look
that finds none writes that too. A store that is down, or a read-back that
fails, writes an event and never stops the look or changes what is picked.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from dev_org.core.board.store.backlog_copy import DIFFERS, CopyRecorder, comparing
from dev_org.core.board.store.task_diff import DIFF_FAILED, DIFFED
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


def _events(store: InMemoryStore, *issues: BoardIssue) -> list[tuple[str, dict[str, object]]]:
    """The journal records one comparison of the store with the issues writes."""
    events: list[tuple[str, dict[str, object]]] = []
    CopyRecorder(store, lambda name, payload: events.append((name, payload)), "github", (OSError,))(issues)
    return events


def test_a_look_that_matches_github_writes_one_event_saying_none() -> None:
    events = _events(_store(_task()), ISSUE)
    differs = [(name, payload) for name, payload in events if name == DIFFERS]
    assert differs == [(DIFFERS, {"compared": 1, "differ": 0})]


@pytest.mark.parametrize("field", ["title", "text", "priority", "status", "labels", "dependencies"])
def test_a_store_differing_in_one_field_names_exactly_that_field(field: str) -> None:
    """A store that differs from GitHub in one field shows exactly one event naming that field."""
    store = _store(_task(**{field: _changed(field)}))
    events = _events(store, ISSUE)
    differs = [(name, payload) for name, payload in events if name == DIFFERS]
    assert len(differs) == 1
    assert differs[0][1]["issue"] == 7
    assert differs[0][1]["fields"] == [field]


def test_each_differing_issue_gets_its_own_event_naming_its_issue_and_field() -> None:
    """Two issues that differ write two events, each naming its own issue and field."""
    second = BoardIssue("8", "Count the rows", frozenset({"prio:2"}), body="## Why\n\nSecond.\n")
    store = _store(
        _task(title="Show the sum"),
        BacklogTask(
            id="t-GH-8",
            title="Count the columns",
            text="## Why\n\nSecond.\n",
            priority="P1",
            labels=["prio:2"],
            dependencies=[],
            author="roy",
            tracker_numbers={"github": 8},
        ),
    )
    differs = [(name, payload) for name, payload in _events(store, ISSUE, second) if name == DIFFERS]
    assert differs == [
        (DIFFERS, {"issue": 7, "title": "Show the total", "stored": True, "fields": ["title"]}),
        (DIFFERS, {"issue": 8, "title": "Count the rows", "stored": True, "fields": ["title"]}),
    ]


def test_an_issue_with_no_stored_task_is_a_difference_without_a_field() -> None:
    events = _events(_store(), ISSUE)
    differs = [(name, payload) for name, payload in events if name == DIFFERS]
    assert differs == [(DIFFERS, {"issue": 7, "title": "Show the total", "stored": False, "fields": []})]


def test_the_two_counts_are_still_recorded_for_the_agreement_report() -> None:
    store = _store(_task(title="Show the sum"))
    events = _events(store, ISSUE)
    assert (DIFFED, {"compared": 1, "differ": 1}) in events


def test_a_store_that_is_down_writes_an_event_and_never_stops_the_look() -> None:
    class Down(InMemoryStore):
        def all_backlog_tasks(self) -> list[BacklogTask]:
            msg = "the database is gone"
            raise OSError(msg)

    events = _events(Down(), ISSUE)
    assert events == [(DIFF_FAILED, {"error": "the database is gone"})]


def test_the_looks_board_step_keeps_the_board_then_reports_each_difference() -> None:
    """The step each look runs saves first, then reads back and names the differing field."""
    kept: list[list[BoardIssue]] = []
    events: list[tuple[str, dict[str, object]]] = []
    store = _store(_task(title="Show the sum"))
    comparing(lambda issues: kept.append(list(issues)), _recorder(store, events))([ISSUE])
    assert kept == [[ISSUE]]
    assert [p["fields"] for n, p in events if n == DIFFERS] == [["title"]]


def test_a_broken_stored_task_in_the_looks_step_writes_an_event_and_lets_the_look_go_on() -> None:
    """A read-back that fails is an event, and the look's own step still ran."""

    class Broken(InMemoryStore):
        def all_backlog_tasks(self) -> list[BacklogTask]:
            msg = "a stored task has no title"
            raise ValueError(msg)

    kept: list[list[BoardIssue]] = []
    events: list[tuple[str, dict[str, object]]] = []
    comparing(lambda issues: kept.append(list(issues)), _recorder(Broken(), events))([ISSUE])
    assert kept == [[ISSUE]]
    assert events == [(DIFF_FAILED, {"error": "a stored task has no title"})]


def _recorder(store: InMemoryStore, events: list[tuple[str, dict[str, object]]]) -> CopyRecorder:
    """The recorder the loop builds, with the tracker and store errors the command layer names."""
    return CopyRecorder(store, lambda n, p: events.append((n, p)), backlog.TRACKER, backlog.UNREADABLE_STORE)


def _changed(field: str) -> object:
    """A value that differs from what ``ISSUE`` shows for one compared field."""
    return {
        "title": "Show the sum",
        "text": BODY + "More.",
        "priority": "P2",
        "status": "delivered",
        "labels": ["ready"],
        "dependencies": ["t-GH-3"],
    }[field]
