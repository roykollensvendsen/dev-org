"""Loop event sink: writes the same task id as the runner (no duplicate rows).

The BoardLoop's audit sink appends to the same trace the engine writes, but
it used the bare issue number ("94") while the runner builds "t-GH-94" — so
one delivery became two work-view rows. The sink must build the same id.
"""

from __future__ import annotations

import json

from dev_org import cli
from dev_org.cli import _loop_event_sink


def test_the_loop_sink_writes_the_runners_task_id(tmp_path, monkeypatch) -> None:
    """The sink's task id matches the delivery runner's (t-GH-<number>)."""
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    trace = tmp_path / "follow.jsonl"

    sink = _loop_event_sink()
    sink("loop.picked", {"external_id": "94", "title": "Tool registry"})

    record = json.loads(trace.read_text(encoding="utf-8").splitlines()[0])
    assert record["task_id"] == "t-GH-94"  # the runner's own id, not "94"


def test_a_sink_event_without_an_external_id_is_harmless(tmp_path, monkeypatch) -> None:
    """A payload with no external id writes an empty task id, not a crash."""
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    trace = tmp_path / "follow.jsonl"

    sink = _loop_event_sink()
    sink("loop.no_eligible", {"open": []})

    record = json.loads(trace.read_text(encoding="utf-8").splitlines()[0])
    assert record["task_id"] == ""
    assert record["event_type"] == "loop.no_eligible"
