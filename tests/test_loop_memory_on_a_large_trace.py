"""A loop cycle and a delivery session read a large trace without holding it (issue #6664).

On 01.01 the out-of-memory killer ended a session: every loop and session held
the whole 600 MB trace as records, several gigabytes each. The old readers
peaked at about five times the file's size. Each test here builds a trace of
about 150 MB, nearly all of it older days, runs the readers in a fresh Python
process, and checks that process's peak resident size stays under 500 MB,
where the old readers would have passed 700 MB.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tracemalloc
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org.foundation.state.trace_records.trace_tail import TraceTail
from dev_org.service import settings
from dev_org.service.loop.loop_wiring import escalation

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

NOW = datetime.now(UTC)
#: The records a week old; with the padding this makes a trace of about 150 MB.
OLD_LINES = 240_000
PADDING = "x" * 600
#: The most a loop cycle or a session may hold at its peak, as the issue asks.
PEAK_RESIDENT_MB = 500
#: The most one reader may allocate at once inside this process: a twentieth of the file.
READER_PEAK_BYTES = 8_000_000

LOOP_CYCLE = """
import resource, sys
from datetime import UTC, datetime
from pathlib import Path
from dev_org.foundation.state.trace_records.trace_tail import TraceTail
from dev_org.service import settings
from dev_org.service.loop.loop_wiring import escalation
trace = Path(sys.argv[1])
settings.CONFIG_DIR = trace.parent
escalation.escalation_has_mergeable = lambda _snapshots: False
escalation.escalation_loop_running = lambda: True
escalation.escalation_alarm_age = lambda: None
assert escalation.escalation_probe(merge_snapshots=None).case is None
tail = TraceTail(trace).read(datetime.now(UTC))
assert [r["event_type"] for r in tail if r.get("task_id") == "t-GH-6652"][-1] == "delivery.ended"
print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024)
"""

SESSION = """
import resource, sys
from pathlib import Path
from dev_org.model.machines.places import parse_limits
from dev_org.service.delivery import delivery_wiring
base = parse_limits('[limits]\\nattempt_time = "22m"\\n')
assert delivery_wiring.issue_attempt_time(base, Path(sys.argv[1]), "GH-6652") == 2 * 1320
print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024)
"""


def _line(event_type: str, at: datetime, **fields: object) -> str:
    record = {"event_type": event_type, "task_id": "t-GH-1", "occurred_at": at.isoformat(), **fields}
    return json.dumps(record)


def _old_lines() -> list[str]:
    """Days of loop records from a week ago, each with a long payload."""
    start = NOW - timedelta(days=7)
    return [
        _line("loop.idle", start + timedelta(seconds=n), payload={"note": PADDING}) for n in range(OLD_LINES)
    ]


def _recent_lines() -> list[str]:
    """A few records of the last hours: one delivery of issue #6652 that ran out its time."""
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
    """A trace of about 150 MB, nearly all of it a week old."""
    trace = tmp_path_factory.mktemp("trace") / "follow.jsonl"
    trace.write_text("\n".join([*_old_lines(), *_recent_lines()]) + "\n", encoding="utf-8")
    return trace


def _peak_resident_mb(script: str, trace: Path) -> int:
    """The peak resident size, in MB, of a fresh Python process running ``script`` on ``trace``."""
    done = subprocess.run(
        [sys.executable, "-c", script, str(trace)], capture_output=True, text=True, check=False, timeout=300
    )
    assert done.returncode == 0, done.stderr
    return int(done.stdout.split()[-1])


def _peak(read: Callable[[], object]) -> int:
    """The most memory Python allocated at once while ``read`` ran."""
    tracemalloc.start()
    try:
        read()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_each_trace_reader_of_a_loop_cycle_holds_little_of_a_large_trace(
    large_trace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The escalation step and the follow tail, the readers that held gigabytes, now allocate little."""
    monkeypatch.setattr(settings, "CONFIG_DIR", large_trace.parent)
    monkeypatch.setattr(escalation, "escalation_has_mergeable", lambda _snapshots: False)
    monkeypatch.setattr(escalation, "escalation_loop_running", lambda: True)
    monkeypatch.setattr(escalation, "escalation_alarm_age", lambda: None)
    assert large_trace.stat().st_size > 100_000_000
    assert _peak(lambda: escalation.escalation_probe(merge_snapshots=None)) < READER_PEAK_BYTES  # type: ignore[arg-type]
    assert _peak(lambda: TraceTail(large_trace).read(NOW)) < READER_PEAK_BYTES


def test_one_loop_cycle_stays_under_500_mb_peak_resident_on_a_large_trace(large_trace: Path) -> None:
    """A loop cycle's trace readers, run in a fresh process on 150 MB, peak under 500 MB resident."""
    assert _peak_resident_mb(LOOP_CYCLE, large_trace) < PEAK_RESIDENT_MB


def test_a_delivery_session_stays_under_500_mb_peak_resident_on_a_large_trace(large_trace: Path) -> None:
    """A session's attempt time streams the trace and still counts the attempt that ran out its time."""
    assert _peak_resident_mb(SESSION, large_trace) < PEAK_RESIDENT_MB
