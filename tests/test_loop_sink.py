"""Loop event sink: writes the same task id as the runner (no duplicate rows).

The BoardLoop's audit sink appends to the same trace the engine writes, but
it used the bare issue number ("94") while the runner builds "t-GH-94" — so
one delivery became two work-view rows. The sink must build the same id.
"""

from __future__ import annotations

import json

from tests.test_architecture_store_contracts import SRC, _line_taking_the_whole_store

from dev_org import cli, settings
from dev_org.loop_wiring.merge_pass import compose_reconcilers
from dev_org.loop_wiring.merge_pass import loop_event_sink as _loop_event_sink
from dev_org.reconcilers import StoreLockReconciler
from dev_org.service import read_trace_records
from dev_org.state.store import InMemoryStore


def test_the_merge_pass_and_escalation_take_no_whole_store() -> None:
    """Both loop steps name only the record contracts they call (issue #3806, epic #2917)."""
    for name in ("loop_wiring/merge_pass.py", "loop_wiring/escalation.py"):
        line = _line_taking_the_whole_store((SRC / name).read_text(encoding="utf-8"))
        assert line is None, f"{name}:{line} takes the whole Store"


def test_the_loop_start_clears_locks_from_the_store_the_caller_has() -> None:
    """The caller still hands in its whole store, and the lock clean-up reads it (issue #3806)."""
    reconcilers = compose_reconcilers("/nonexistent", InMemoryStore())
    lock_step = next(step for step in reconcilers if isinstance(step, StoreLockReconciler))
    assert lock_step.list_leftover() == []  # an empty store leaves no expired lock to clear


def test_the_loop_sink_writes_the_runners_task_id(tmp_path, monkeypatch) -> None:
    """The sink's task id matches the delivery runner's (t-GH-<number>)."""
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)  # the loop sink reads the settings folder
    trace = tmp_path / "follow.jsonl"

    sink = _loop_event_sink()
    sink("loop.picked", {"external_id": "94", "title": "Tool registry"})

    record = json.loads(trace.read_text(encoding="utf-8").splitlines()[0])
    assert record["task_id"] == "t-GH-94"  # the runner's own id, not "94"


def test_a_sink_event_without_an_external_id_is_harmless(tmp_path, monkeypatch) -> None:
    """A payload with no external id writes an empty task id, not a crash."""
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)  # the loop sink reads the settings folder
    trace = tmp_path / "follow.jsonl"

    sink = _loop_event_sink()
    sink("loop.no_eligible", {"open": []})

    record = json.loads(trace.read_text(encoding="utf-8").splitlines()[0])
    assert record["task_id"] == ""
    assert record["event_type"] == "loop.no_eligible"


def test_the_trace_reader_skips_a_torn_final_line(tmp_path) -> None:
    """A kill mid-append must not stop the loop: a torn line is skipped.

    Regression for the 2026-12-05 night, when a loop killed mid-write left
    a torn JSON line at the trace tail; the reader's tolerance is the
    property LOG-R24 pins (the writer's atomic append is its other half).
    """
    trace = tmp_path / "follow.jsonl"
    trace.write_text(
        '{"event_type": "loop.picked", "task_id": "t-GH-1"}\n'
        '{"event_type": "task.progress", "task_id": "t-GH-1", "occurred_at": "2026-12-05T09:0'
    )

    records = read_trace_records(trace)

    assert [record["event_type"] for record in records] == ["loop.picked"]
