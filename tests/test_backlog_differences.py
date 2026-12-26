"""The report of where the stored tasks and the tracker's tasks differ (issue #4524)."""

from __future__ import annotations

import json

from dev_org.core.backlog_graph.differences import FieldDifference, compare
from dev_org.state.models import BacklogTask


def _task(task_id: str, **fields: object) -> BacklogTask:
    named = {"id": task_id, "title": f"Task {task_id}", "author": "owner"}
    return BacklogTask.model_validate({**named, **fields})


def test_each_missing_task_and_differing_field_is_named() -> None:
    """A task on one side only is named, and each differing field carries both values."""
    stored = [
        _task("t-4", status="open", priority="P1", tracker_numbers={"github": 4}),
        _task("t-1"),
        _task("t-2", labels=["bug"], dependencies=["t-1"]),
    ]
    tracker = [
        _task("t-2", labels=["bug", "ready"], dependencies=["t-3"]),
        _task("t-3"),
        _task("t-4", status="closed", priority="P1", tracker_numbers={"github": 5}),
    ]
    found = compare(stored, tracker)
    assert found.missing_in_store == ("t-3",)
    assert found.missing_in_tracker == ("t-1",)
    assert found.fields == (
        FieldDifference("t-2", "labels", ["bug"], ["bug", "ready"]),
        FieldDifference("t-2", "dependencies", ["t-1"], ["t-3"]),
        FieldDifference("t-4", "status", "open", "closed"),
        FieldDifference("t-4", "tracker_numbers", {"github": 4}, {"github": 5}),
    )


def test_equal_tasks_and_reordered_labels_report_nothing() -> None:
    """Neither equal lists nor another order of tasks, labels or dependencies is a difference."""
    stored = [_task("t-1"), _task("t-2", labels=["bug", "ready"], dependencies=["t-1", "t-9"])]
    reordered = [_task("t-2", labels=["ready", "bug"], dependencies=["t-9", "t-1"]), _task("t-1")]
    nothing = compare([], [])
    assert (nothing.missing_in_store, nothing.missing_in_tracker, nothing.fields) == ((), (), ())
    assert compare(stored, stored) == nothing
    assert compare(stored, reordered) == nothing


def test_the_report_document_carries_its_count() -> None:
    """One versioned document that survives JSON, with a count that is 0 only on an empty day."""
    found = compare([_task("t-1"), _task("t-2")], [_task("t-2", title="New", status="closed"), _task("t-3")])
    document = found.document()
    assert json.loads(json.dumps(document)) == document
    assert document == {
        "schema": "dev-org.backlog-differences.v1",
        "count": 4,
        "missing_in_store": ["t-3"],
        "missing_in_tracker": ["t-1"],
        "fields": [
            {"task_id": "t-2", "field": "title", "stored": "Task t-2", "tracker": "New"},
            {"task_id": "t-2", "field": "status", "stored": "open", "tracker": "closed"},
        ],
    }
    assert compare([_task("t-1")], [_task("t-1")]).document()["count"] == 0
