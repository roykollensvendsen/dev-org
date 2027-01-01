"""Reading the trace back asks only for the records it fills in.

Issue #3051: the trace is the file where the loop writes down what happened.
Reading it fills in issues, attempts and events. The test loads one into a
stand-in that offers those operations and nothing else, so reaching for another
kind of record fails with a missing operation.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, get_protocol_members

from dev_org.foundation.state.store import AttemptStore, EventStore, InMemoryStore, TaskStore
from dev_org.foundation.state.trace_records import trace

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.foundation.state.models import Attempt, Task

_LINES: list[dict[str, object]] = [
    {"event_type": "loop.picked", "title": "Fix the title"},
    {"event_type": "task.progress", "attempt_id": "a-1", "payload": {"step": "tests"}},
    {"event_type": "task.progress", "attempt_id": "a-2", "payload": {"step": "retry"}},
    {"event_type": "delivery.ended", "attempt_id": "a-2"},
]


def _operations(*contracts: type) -> set[str]:
    """Every operation the contracts offer together."""
    return {name for contract in contracts for name in get_protocol_members(contract)}


def _only(kept: InMemoryStore, *contracts: type) -> Any:
    """A stand-in over ``kept`` with the operations of ``contracts`` and no others."""
    operations = {name: staticmethod(getattr(kept, name)) for name in _operations(*contracts)}
    return type("OnlyThese", (), operations)()


def _write_trace(path: Path) -> Path:
    """A trace of one issue, one minute between its lines: a pick, two attempts and an end."""
    lines = [
        json.dumps({"task_id": "t-1", "occurred_at": f"2026-12-22T08:0{minute}:00+00:00", **line})
        for minute, line in enumerate(_LINES)
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _without_load_time(records: Sequence[Task | Attempt]) -> list[dict[str, object]]:
    """The records without the times that say when each was loaded, not what the trace says."""
    return [record.model_dump(exclude={"created_at", "updated_at", "started_at"}) for record in records]


def _names_used(source: str) -> set[str]:
    """Every name a source text imports, reads or reaches through a module."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.alias):
            names.add(node.name)
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    return names


def test_a_trace_loads_the_same_with_only_issues_attempts_and_events(tmp_path: Path) -> None:
    path = _write_trace(tmp_path / "follow.jsonl")
    whole, kept = InMemoryStore(), InMemoryStore()
    fewer = _only(kept, TaskStore, AttemptStore, EventStore)
    assert not hasattr(fewer, "save_reservation")

    assert trace.load_trace(path, fewer) == trace.load_trace(path, whole) == len(_LINES)

    assert [task.title for task in kept.all_tasks()] == ["Fix the title"]
    attempts = kept.attempts_for_task("t-1")
    assert {attempt.id: attempt.status for attempt in attempts} == {
        "a-t-1": "completed",
        "a-1": "completed",
        "a-2": "completed",
    }
    assert [event.event_type for event in kept.all_events()] == [line["event_type"] for line in _LINES]
    assert _without_load_time(kept.all_tasks()) == _without_load_time(whole.all_tasks())
    assert _without_load_time(attempts) == _without_load_time(whole.attempts_for_task("t-1"))
    assert kept.all_events() == whole.all_events()


def test_reading_the_trace_names_no_store_with_every_kind_of_record() -> None:
    whole = {"Store", "InMemoryStore"}
    assert whole <= _names_used("from dev_org.foundation.state.store import InMemoryStore, Store")
    assert not whole & _names_used(Path(str(trace.__file__)).read_text(encoding="utf-8"))

    needed = _operations(TaskStore, AttemptStore, EventStore)
    assert get_protocol_members(trace.TraceRecords) == needed
    asked = {
        name: function.__annotations__["store"]
        for name, function in vars(trace).items()
        if "store" in getattr(function, "__annotations__", {})
    }
    assert asked == {
        "load_trace": "TraceRecords",
        "_ingest_trace_record": "TraceRecords",
        "_attempt_of_record": "AttemptStore",
        "_latest_attempt": "AttemptStore",
        "_close_attempts": "AttemptStore",
    }
