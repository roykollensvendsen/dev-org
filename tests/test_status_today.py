"""TODAY counts what ended today, closed issues included (issue t-GH-991).

The board lists only open issues, and an issue closes when its pull request
merges, so the overview used to say ``0 merged`` on a day of many merges.
These pin the counts to the durable log: a merge whose issue closed today
counts once, a merge yesterday does not count, and a failure today does.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import pytest

from dev_org.commands import status as status_module
from dev_org.commands.status import gather as status_gather
from dev_org.core.board import BoardIssue
from dev_org.state.models import Attempt, Event, Task
from dev_org.state.store import InMemoryStore

#: The moment the overview is read: 2026-12-15, 14:00 UTC.
NOW = datetime(2026, 12, 15, 14, 0, tzinfo=UTC).astimezone()


def _task(store: InMemoryStore, number: str) -> Task:
    task = Task(
        id=f"t-GH-{number}",
        organization_id="roy",
        project_id="dev-org",
        title=f"Issue {number}",
        external_id=number,
    )
    store.save_task(task)
    return task


def _attempt(
    store: InMemoryStore, task: Task, status: Literal["completed", "failed"], ended: datetime
) -> Attempt:
    attempt = Attempt(
        id=f"a-{task.id}",
        task_id=task.id,
        status=status,
        started_at=ended - timedelta(minutes=20),
        ended_at=ended,
    )
    store.save_attempt(attempt)
    return attempt


def _merged(store: InMemoryStore, task: Task, attempt: Attempt, at: datetime) -> None:
    store.append_event(
        Event(
            id=f"e-{task.id}",
            event_type="pr.merged",
            organization_id="roy",
            project_id="dev-org",
            task_id=task.id,
            attempt_id=attempt.id,
            source="dev-org",
            occurred_at=at,
            payload={"pr": 1, "merge_commit": "abc", "by": "dev-org", "rule": "green_complete_unprotected"},
        )
    )


@pytest.fixture
def store() -> InMemoryStore:
    """The log of the day: #1 merged today and closed, #2 merged yesterday, #3 failed today."""
    log = InMemoryStore()
    today = _task(log, "1")
    _merged(log, today, _attempt(log, today, "completed", NOW - timedelta(hours=2)), NOW - timedelta(hours=1))
    yesterday = _task(log, "2")
    attempt = _attempt(log, yesterday, "completed", NOW - timedelta(days=1))
    _merged(log, yesterday, attempt, NOW - timedelta(days=1))
    failed = _task(log, "3")
    _attempt(log, failed, "failed", NOW - timedelta(minutes=30))
    return log


@pytest.fixture
def overview(monkeypatch: pytest.MonkeyPatch, store: InMemoryStore) -> status_module.Overview:
    """The overview read with the board holding only the failed #3 open."""
    open_issue = BoardIssue(external_id="3", title="Failed today", labels=frozenset({"ready"}))
    monkeypatch.setattr(status_gather, "_now", lambda: NOW)
    monkeypatch.setattr(status_gather, "_board", lambda _repo: [open_issue])
    monkeypatch.setattr(status_gather, "_store", lambda: store)
    return status_module.read_overview([])


def test_a_merge_today_whose_issue_closed_counts_once(overview: status_module.Overview) -> None:
    """#1 is no longer on the board, yet it merged today: one merge, counted once."""
    merged, _failed, _partial = overview.today_counts()
    assert merged == 1
    assert overview.endings["merged"] == {"1"}


def test_a_merge_yesterday_does_not_count(overview: status_module.Overview) -> None:
    """#2 merged before midnight, so it is no part of today."""
    assert "2" not in overview.endings["merged"]
    assert "2" not in overview.endings["failed"]


def test_a_failure_today_counts_as_failed(overview: status_module.Overview) -> None:
    """#3 failed today: one failure, even though it also sits in NEXT."""
    _merged_count, failed, partial = overview.today_counts()
    assert failed == 1
    assert partial == 0


def test_the_today_header_and_document_carry_the_counts(overview: status_module.Overview) -> None:
    """Both the text view and the document say ``1 merged, 1 failed, 0 partial``."""
    lines = status_module.overview_lines(overview)
    assert "TODAY 1 merged, 1 failed, 0 partial" in lines
    document: Any = status_module.overview_document(overview)
    today = document["blocks"]["today"]
    assert (today["merged"], today["failed"], today["partial"]) == (1, 1, 0)


def test_a_completed_attempt_on_a_closed_issue_counts_without_a_merge_event(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryStore
) -> None:
    """A merge the log missed still counts when the issue closed after a completed attempt today."""
    closed = _task(store, "4")
    _attempt(store, closed, "completed", NOW - timedelta(minutes=5))
    monkeypatch.setattr(status_gather, "_now", lambda: NOW)
    monkeypatch.setattr(status_gather, "_board", lambda _repo: [])
    monkeypatch.setattr(status_gather, "_store", lambda: store)
    overview = status_module.read_overview([])
    assert overview.endings["merged"] == {"1", "4"}
