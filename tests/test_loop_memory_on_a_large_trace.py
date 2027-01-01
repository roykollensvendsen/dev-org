"""A loop cycle and a delivery session read a large trace without holding it (issue #6664).

On 01.01 the out-of-memory killer ended a session: every loop and session held
the whole 600 MB trace as records, several gigabytes each. Each test here
builds a trace of many megabytes, nearly all of it older days, and checks
that the readers' peak allocation stays a small part of the file's size.
"""

from __future__ import annotations

import json
import tracemalloc
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org import delivery_wiring, settings
from dev_org.core import limits
from dev_org.loop_wiring import escalation
from dev_org.trace_records.trace_tail import TraceTail

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from dev_org.core.escalation import EscalationProbe

NOW = datetime.now(UTC)
#: The trace built here; the old readers held about five times this at their peak.
OLD_LINES = 60_000
#: The most the readers may allocate at once: a fifth of the file.
PEAK_LIMIT = 8_000_000
PADDING = "x" * 600


def _line(event_type: str, at: datetime, **fields: object) -> str:
    record = {"event_type": event_type, "task_id": "t-GH-1", "occurred_at": at.isoformat(), **fields}
    return json.dumps(record)


def _old_lines() -> list[str]:
    """A day of loop records from a week ago, each with a long payload."""
    start = NOW - timedelta(days=7)
    return [
        _line("loop.idle", start + timedelta(seconds=n), payload={"note": PADDING}) for n in range(OLD_LINES)
    ]


def _recent_lines() -> list[str]:
    """A few records of the last hours: one failed delivery of issue #6652 with its attempt."""
    at = NOW - timedelta(hours=1)
    attempt = "a-t-GH-6652-1"
    return [
        _line("loop.picked", at, task_id="t-GH-6652", attempt_id=attempt),
        _line("loop.failed", at + timedelta(minutes=5), task_id="t-GH-6652"),
        _line(
            "delivery.ended",
            at + timedelta(minutes=40),
            task_id="t-GH-6652",
            attempt_id=attempt,
            payload={"outcome": "draft", "external_id": "GH-6652"},
        ),
    ]


@pytest.fixture(scope="module")
def large_trace(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A trace of about 40 MB, nearly all of it a week old."""
    trace = tmp_path_factory.mktemp("trace") / "follow.jsonl"
    trace.write_text("\n".join([*_old_lines(), *_recent_lines()]) + "\n", encoding="utf-8")
    return trace


def _peak(read: Callable[[], object]) -> int:
    """The most memory Python allocated at once while ``read`` ran."""
    tracemalloc.start()
    try:
        read()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_one_loop_cycle_reads_a_large_trace_in_little_memory(
    large_trace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The escalation step and the follow tail keep only the recent records, not the file."""
    assert large_trace.stat().st_size > 5 * PEAK_LIMIT
    monkeypatch.setattr(settings, "CONFIG_DIR", large_trace.parent)
    monkeypatch.setattr(escalation, "escalation_has_mergeable", lambda _snapshots: False)
    monkeypatch.setattr(escalation, "escalation_loop_running", lambda: True)
    monkeypatch.setattr(escalation, "escalation_alarm_age", lambda: None)
    probes: list[EscalationProbe] = []
    tails: list[list[dict[str, object]]] = []

    def cycle() -> None:
        probes.append(escalation.escalation_probe(merge_snapshots=None))  # type: ignore[arg-type]
        tails.append(TraceTail(large_trace).read(NOW))

    assert _peak(cycle) < PEAK_LIMIT
    assert probes[0].case is None
    assert [r["event_type"] for r in tails[0] if r.get("task_id") == "t-GH-6652"][-1] == "delivery.ended"


def test_a_delivery_session_reads_a_large_trace_in_little_memory(large_trace: Path) -> None:
    """A session's attempt time streams the trace, keeps each attempt's start, and still counts the long one."""
    base = limits.parse_limits('[limits]\nattempt_time = "22m"\n')
    found: list[int] = []
    assert (
        _peak(lambda: found.append(delivery_wiring.issue_attempt_time(base, large_trace, "GH-6652")))
        < PEAK_LIMIT
    )
    assert found == [2 * 1320]
