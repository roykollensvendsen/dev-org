"""The follow trace fallback prints the same rows on its small store as on the whole store (issue #5452).

When the durable log cannot be trusted, ``dev-org follow`` loads the trace into
its own store of issues, attempts and events, and prints a row per delivery.
Before epic #2917 that store was the whole record store. This test plays one
trace of three deliveries through both and compares every printed line.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.state.trace_records.recovery import RecoveryStore
from dev_org.service.journal.follow import watch as follow_watch

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _line(event: str, task: str, minute: int, **payload: object) -> dict[str, object]:
    """One trace record of a delivery, a minute apart from the others."""
    return {
        "event_type": event,
        "task_id": task,
        "attempt_id": f"a-{task}",
        "title": f"Work on {task}",
        "occurred_at": f"2026-12-28T09:{minute:02d}:00+00:00",
        "payload": payload,
    }


#: A merged delivery, one still at work, and one that failed, as the loop records them.
_TRACE = [
    _line("loop.picked", "t-GH-1", 0, external_id=1),
    _line("task.progress", "t-GH-1", 1, files=["src/a.py"], agent_reported=True),
    _line("loop.merged", "t-GH-1", 2, pr=11),
    _line("loop.picked", "t-GH-2", 3, external_id=2),
    _line("task.progress", "t-GH-2", 4, files=["src/b.py"], agent_reported=True),
    _line("loop.picked", "t-GH-3", 5, external_id=3),
    _line("delivery.ended", "t-GH-3", 6, reason="red checks"),
]


def _printed(trace: Path, store: object, capsys: pytest.CaptureFixture[str]) -> list[str]:
    """What the trace fallback prints when it loads ``trace`` into ``store``."""
    vars(follow_watch)["_follow_recovery"](trace, behind=True, store=store)
    return capsys.readouterr().out.splitlines()


def test_the_trace_fallback_prints_the_same_rows_on_the_small_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The small store gives every row the whole store gave, one per delivery the trace names."""
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(record) + "\n" for record in _TRACE), encoding="utf-8")
    small = _printed(trace, RecoveryStore(), capsys)
    whole = _printed(trace, InMemoryStore(), capsys)
    assert small == whole
    rows = [line for line in small if line.startswith("  ")]
    assert [task for task in ("t-GH-1", "t-GH-2", "t-GH-3") if any(task in row for row in rows)] == [
        "t-GH-1",
        "t-GH-2",
        "t-GH-3",
    ]
