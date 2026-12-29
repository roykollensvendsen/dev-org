"""Each line of the trace file names its record shape (issue #5777, LOG-R22).

The writer stamps ``schema`` on every line it writes, a line written before
that is read as ``dev-org.event.v1``, and the event store's row for the same
event names the same shape.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.state import trace_file
from dev_org.state.store import InMemoryStore
from dev_org.state.trace_event import event_from_trace, schema_of

if TYPE_CHECKING:
    import pathlib

_RECORD: dict[str, object] = {
    "event_type": "task.progress",
    "task_id": "t-1",
    "source": "acp",
    "occurred_at": "2026-12-29T10:00:00+00:00",
    "payload": {"note": "one"},
}


def _lines(trace: pathlib.Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]


def test_every_line_the_writer_offers_names_its_schema(tmp_path: pathlib.Path) -> None:
    trace = tmp_path / "follow.jsonl"
    trace_file.append_record(trace, dict(_RECORD))
    backup = trace_file.back_up(trace)
    trace.write_text("", encoding="utf-8")  # the trace was cut, so the merge writes trace.shrank
    trace_file.merge_back(backup, trace)
    lines = _lines(trace)
    assert [line["event_type"] for line in lines] == ["task.progress", "trace.shrank"]
    assert {line["schema"] for line in lines} == {"dev-org.event.v1"}


def test_the_writer_leaves_the_callers_record_alone(tmp_path: pathlib.Path) -> None:
    record = dict(_RECORD)
    trace_file.append_record(tmp_path / "follow.jsonl", record)
    assert "schema" not in record


def test_a_line_from_before_the_schema_field_reads_as_v1(tmp_path: pathlib.Path) -> None:
    trace = tmp_path / "follow.jsonl"
    trace.write_text(json.dumps(_RECORD) + "\n", encoding="utf-8")
    (old,) = _lines(trace)
    assert "schema" not in old
    assert schema_of(old) == "dev-org.event.v1"
    assert event_from_trace(old, task_id="t-1", attempt_id="").schema_version == "dev-org.event.v1"


def test_the_store_row_and_the_trace_line_name_the_same_schema(tmp_path: pathlib.Path) -> None:
    trace = tmp_path / "follow.jsonl"
    trace_file.append_record(trace, dict(_RECORD))
    (line,) = _lines(trace)
    store = InMemoryStore()
    event = event_from_trace(line, task_id="t-1", attempt_id="")
    store.append_event(event)
    (row,) = store.events_for_task("t-1")
    assert row.schema_version == line["schema"] == schema_of(line)
