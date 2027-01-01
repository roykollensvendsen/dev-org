"""A delivery that has ended never shows as running in the Now tab (issue #1600).

On 18 Dec issue #1516 showed as running for 514 minutes after its delivery
ended: the runner writes ``delivery.ended`` with the task id only, and the
readers looked for the issue in the payload alone.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.entries.tui import real_world
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.state.trace_records.trace import load_trace
from dev_org.foundation.state.trace_records.trace_tail import TraceTail

if TYPE_CHECKING:
    from pathlib import Path

START = datetime(2026, 12, 18, 5, 24, tzinfo=UTC)
ATTEMPT = "a-t-GH-1516-5caee56de74b"


def _at(minutes: float) -> str:
    return (START + timedelta(minutes=minutes)).isoformat()


def _issue_1516() -> list[dict[str, object]]:
    """Issue #1516's records in the order the trace wrote them."""
    ext = {"external_id": "1516", "title": "The journal's stores leave the log package file"}
    return [
        {"event_type": "loop.picked", "task_id": "t-GH-1516", "occurred_at": _at(0), "payload": ext},
        {
            "event_type": "session.started",
            "task_id": "t-GH-1516",
            "attempt_id": ATTEMPT,
            "occurred_at": _at(1),
        },
        {"event_type": "pr.opened", "task_id": "t-GH-1516", "attempt_id": ATTEMPT, "occurred_at": _at(17)},
        {
            "event_type": "delivery.ended",
            "task_id": "t-GH-1516",
            "attempt_id": ATTEMPT,
            "occurred_at": _at(17),
            "payload": {"reason": "opened a pull request"},
        },
        {"event_type": "loop.skipped", "task_id": "t-GH-1516", "occurred_at": _at(22), "payload": ext},
        {"event_type": "loop.skipped", "task_id": "t-GH-1516", "occurred_at": _at(26), "payload": ext},
    ]


def test_skips_after_the_end_leave_no_running_row(tmp_path: Path) -> None:
    records = _issue_1516()
    now = START + timedelta(minutes=30)
    world = real_world.build(records, now=now)
    assert [i for i in world.issues if i.state == "running"] == []
    assert world.sessions == []

    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    tail = TraceTail(trace)
    tail.read(now)
    assert tail.open == {}

    store = InMemoryStore()
    load_trace(trace, store)
    attempts = store.attempts_for_task("t-GH-1516")
    assert attempts
    assert all(a.status == "completed" for a in attempts)


def _still_open() -> list[dict[str, object]]:
    """Issue #1516's start and session, with no end ever written."""
    return _issue_1516()[:3]


def test_a_closed_issue_is_never_running() -> None:
    now = START + timedelta(minutes=20)
    assert 1516 in real_world.running(_still_open(), now=now)
    assert real_world.running(_still_open(), now=now, closed={1516}) == {}


def test_a_long_quiet_delivery_with_no_live_process_is_not_running() -> None:
    later = START + timedelta(minutes=514)
    assert real_world.running(_still_open(), now=later) == {}
    assert 1516 in real_world.running(_still_open(), now=later, live={1516})
    world = real_world.build(_still_open(), now=later)
    assert [i for i in world.issues if i.state == "running"] == []
