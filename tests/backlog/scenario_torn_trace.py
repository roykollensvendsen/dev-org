"""Scenario: a torn trace tail does not stop the loop or the reader.

Failure class (2026-12-05): a loop killed mid-append left a torn JSON
line; the night observed a silent loop feeding the stuck-restart cycle.
This runs the whole loop with the real event sink over a trace whose
tail is torn: the loop must complete its pass, append its own valid line
after the torn one, and the trace reader must skip the torn line.
"""

from __future__ import annotations

import json

from tests.backlog.backlog import (
    Recorded,
    build_backlog,
    issue_file,
    ready_body,
)

from dev_org import service
from dev_org.cli import _loop_event_sink
from dev_org.core.board_loop import BoardLoop
from dev_org.service import _fetch_open_issues


def run(tmp_path, monkeypatch) -> None:
    """Run the scenario, asserting the loop journals past the torn line."""
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    trace = tmp_path / "follow.jsonl"
    trace.write_text(
        '{"event_type": "loop.picked", "task_id": "t-GH-9"}\n'
        '{"event_type": "task.progress", "task_id": "t-GH-9", "occurred_at": "2026-12-05T09:0'
    )
    directory = tmp_path / "backlog"
    build_backlog(
        directory,
        [
            issue_file(
                "1",
                "Ready despite the torn trace",
                ["type:delivery", "prio:2", "ready"],
                ready_body(),
            )
        ],
    )

    recorded = Recorded()
    loop = BoardLoop(
        fetch=lambda: _fetch_open_issues(f"local:{directory}"),
        deliver=recorded.deliver,
        on_event=_loop_event_sink(),
    )
    loop.run_once()

    assert recorded.started == ["1"], recorded.started
    lines = trace.read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[-1]), "the loop appended a valid line after the torn one"
    records = service._read_trace_records(trace)  # noqa: SLF001 - the reader is the property under test
    assert all(isinstance(record, dict) for record in records)
