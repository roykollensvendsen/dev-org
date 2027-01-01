"""The stored tasks are compared with the open issues they copy (issue #4558)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.store.task_diff import DIFF_FAILED, DIFFED, DiffRecorder, TaskDifference, task_diff
from dev_org.entries.commands import work
from dev_org.foundation.state.models import BacklogTask
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue
from dev_org.service import settings
from dev_org.service.journal.sinks import records
from dev_org.service.loop import loop_events

if TYPE_CHECKING:
    from pathlib import Path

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


def test_a_task_that_says_the_same_as_its_issue_does_not_differ() -> None:
    found = task_diff([ISSUE], [_task()], tracker="github")
    assert found.counts() == {"compared": 1, "differ": 0}
    assert found.lines() == ["nothing differs: 1 open issues compared with their stored tasks"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("title", "Show the sum"),
        ("text", BODY + "More."),
        ("priority", "P2"),
        ("status", "delivered"),
        ("labels", ["ready"]),
        ("dependencies", ["t-GH-3"]),
    ],
)
def test_each_field_that_differs_is_named_alone(field: str, value: object) -> None:
    found = task_diff([ISSUE], [_task(**{field: value})], tracker="github")
    assert found.differences == (TaskDifference(7, "Show the total", (field,)),)


def test_an_open_issue_with_no_stored_task_counts_as_a_difference() -> None:
    found = task_diff([ISSUE], [_task(tracker_numbers={"linear": 7})], tracker="github")
    assert found.counts() == {"compared": 1, "differ": 1}
    assert found.lines() == ["#7 has no stored task: Show the total"]


def test_labels_and_dependencies_in_another_order_are_not_a_difference() -> None:
    reordered = _task(labels=["prio:1", "ready"], dependencies=["t-GH-3", "t-GH-4"])
    found = task_diff([ISSUE], [reordered], tracker="github")
    assert found.differences == ()


def test_a_dependency_is_compared_by_the_issue_number_its_task_carries() -> None:
    other = _task(id="own-1", tracker_numbers={"github": 3})
    agrees = _task(dependencies=["own-1", "t-GH-4"])
    assert not task_diff([ISSUE], [other, agrees], tracker="github").differences
    unknown = _task(dependencies=["own-9", "t-GH-3", "t-GH-4"])
    assert task_diff([ISSUE], [unknown], tracker="github").differences[0].fields == ("dependencies",)


def test_each_board_look_records_the_two_counts_in_the_trace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The loop's own keeping step and event sink, as the work command wires them."""
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(records, "log_store_writer", lambda: lambda _record: None)
    sink = loop_events.loop_event_sink(durable=lambda _record: None)
    store = _store(_task(title="Show the sum"))
    loop = BoardLoop(
        fetch=lambda: [ISSUE],
        deliver=lambda _issue: None,
        select_fn=lambda *_args, **_kwargs: None,
        on_event=sink,
        keep_board=work.board_keeper(store, sink),  # type: ignore[arg-type]
    )

    loop.run(max_cycles=2, sleep=lambda _seconds: None, interval_s=60)

    trace = [json.loads(line) for line in (tmp_path / "follow.jsonl").read_text("utf-8").splitlines()]
    diffed = [record["payload"] for record in trace if record["event_type"] == DIFFED]
    assert diffed == [{"compared": 1, "differ": 1}] * 2
    assert set(store.load_dependency_graph()) == {7}


def test_a_store_that_cannot_be_read_is_recorded_and_never_stops_the_look() -> None:
    class Down(InMemoryStore):
        def all_backlog_tasks(self) -> list[BacklogTask]:
            msg = "the database is gone"
            raise OSError(msg)

    events: list[tuple[str, dict[str, object]]] = []
    DiffRecorder(Down(), lambda name, payload: events.append((name, payload)), "github", (OSError,))([ISSUE])
    assert events == [(DIFF_FAILED, {"error": "the database is gone"})]


def test_a_loop_without_a_store_has_no_board_step() -> None:
    assert work.board_keeper(None, lambda _name, _payload: None) is None
