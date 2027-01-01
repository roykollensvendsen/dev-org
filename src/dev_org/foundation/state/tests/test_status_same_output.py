"""``dev-org status`` prints the same from only the records it reads (issue #3279).

Epic #2917 narrows every reader of the record store to the kinds of record it
uses. The overview asks for ``StatusRecords``; the stand-in below offers that
contract's operations from a full in-memory store and nothing else, so a
reach for another kind of record fails with AttributeError, and a change in
what the overview reads shows as a different screen.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

from dev_org.entries.commands import status as status_module
from dev_org.entries.commands.status import gather
from dev_org.entries.commands.status.render import overview_document, overview_lines
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    import pytest

#: The moment the overview is read: 2026-12-15, 14:00 UTC.
NOW = datetime(2026, 12, 15, 14, 0, tzinfo=UTC).astimezone()


class _Only:
    """Offers the operations a contract and its parents declare, from a full store, and no other."""

    def __init__(self, full: InMemoryStore, contract: type) -> None:
        for part in contract.__mro__:
            for name in vars(part):
                if not name.startswith("_"):
                    setattr(self, name, getattr(full, name))


def _store() -> InMemoryStore:
    """Issue 1 merged an hour ago, issue 2 runs now, issue 3 failed today."""
    log = InMemoryStore()
    hour = timedelta(hours=1)
    attempts = [
        Attempt(
            id="a-1", task_id="t-GH-1", status="completed", started_at=NOW - 3 * hour, ended_at=NOW - 2 * hour
        ),
        Attempt(id="a-2", task_id="t-GH-2", status="running", started_at=NOW - hour / 3),
        Attempt(id="a-3", task_id="t-GH-3", status="failed", started_at=NOW - hour, ended_at=NOW - hour / 2),
    ]
    for attempt in attempts:
        number = attempt.task_id.removeprefix("t-GH-")
        log.save_task(Task(id=attempt.task_id, organization_id="roy", project_id="dev-org", title=number))
        log.save_attempt(attempt)
    log.append_event(
        Event(
            id="e-1",
            event_type="pr.merged",
            organization_id="roy",
            project_id="dev-org",
            task_id="t-GH-1",
            attempt_id="a-1",
            source="dev-org",
            occurred_at=NOW - timedelta(hours=1),
            payload={"pr": 1, "merge_commit": "abc", "by": "dev-org", "rule": "green_complete_unprotected"},
        )
    )
    return log


def _read(monkeypatch: pytest.MonkeyPatch, store: object) -> status_module.Overview:
    """The overview with issues 2 and 3 open on the board."""
    board = [BoardIssue(external_id=n, title=n, labels=frozenset({"ready"})) for n in ("2", "3")]
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_board", lambda _repo: board)
    monkeypatch.setattr(status_module, "_store", lambda: store)
    return status_module.read_overview([])


def test_status_prints_the_same_from_only_the_records_it_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    full = _read(monkeypatch, _store())
    fewer_store = cast("gather.StatusRecords", _Only(_store(), gather.StatusRecords))
    assert not hasattr(fewer_store, "get_session")

    fewer = _read(monkeypatch, fewer_store)

    assert overview_lines(fewer) == overview_lines(full)
    assert overview_document(fewer) == overview_document(full)
    assert any("merged" in line for line in overview_lines(full))
