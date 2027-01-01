"""A loop cycle and a delivery session read a large trace without holding it (issue #6664).

On 01.01 the out-of-memory killer ended a session: every loop and session held
the whole 600 MB trace as records, several gigabytes each. Each test here runs
the readers in a fresh Python process, once on an empty trace and once on a
320 MB trace that is nearly all older days, and checks that the large trace
adds at most 150 MB to the process's peak resident size. The 600 MB copy of
the issue is measured in the pull request; it takes too long for the suite.

The peak is the child's own high-water mark (``VmHWM``). ``ru_maxrss`` is not
used: Linux carries it over from the parent through fork and exec, so it
reported the pytest worker's own peak, 510 MB and once 1044 MB, in CI run
53166830255 on PR #6692.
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
    from collections.abc import Callable, Iterator
    from pathlib import Path

NOW = datetime.now(UTC)
#: The records a week old; with the padding this makes a trace of about 320 MB,
#: more than twice the margin, so a reader that held even the raw file would fail.
OLD_LINES = 450_000
PADDING = "x" * 600
#: The most the large trace may add to a loop cycle's or a session's peak, as the issue asks.
EXTRA_PEAK_MB = 150
#: The most one reader may allocate at once inside this process: a fortieth of the file.
READER_PEAK_BYTES = 8_000_000

#: The child's own peak resident size in MB, fresh after exec, unlike ``ru_maxrss``.
PRINT_PEAK = """
def _peak_mb():
    for line in open("/proc/self/status", encoding="utf-8"):
        if line.startswith("VmHWM:"):
            return int(line.split()[1]) // 1024
print(_peak_mb())
"""

LOOP_CYCLE = """
import sys
from datetime import UTC, datetime
from pathlib import Path
from dev_org.foundation.state.trace_records.trace_tail import TraceTail
from dev_org.service import settings
from dev_org.service.loop.loop_wiring import escalation
trace, large = Path(sys.argv[1]), sys.argv[2] == "large"
settings.CONFIG_DIR = trace.parent
escalation.escalation_has_mergeable = lambda _snapshots: False
escalation.escalation_loop_running = lambda: True
escalation.escalation_alarm_age = lambda: None
assert escalation.escalation_probe(merge_snapshots=None).case is None
tail = TraceTail(trace).read(datetime.now(UTC))
ended = [r["event_type"] for r in tail if r.get("task_id") == "t-GH-6652"]
assert ended[-1:] == (["delivery.ended"] if large else [])
"""

SESSION = """
import sys
from pathlib import Path
from dev_org.model.machines.places import parse_limits
from dev_org.service.delivery import delivery_wiring
base = parse_limits('[limits]\\nattempt_time = "22m"\\n')
runs = 2 if sys.argv[2] == "large" else 1
assert delivery_wiring.issue_attempt_time(base, Path(sys.argv[1]), "GH-6652") == runs * 1320
"""


def _line(event_type: str, at: datetime, **fields: object) -> str:
    record = {"event_type": event_type, "task_id": "t-GH-1", "occurred_at": at.isoformat(), **fields}
    return json.dumps(record) + "\n"


def _old_lines() -> Iterator[str]:
    """Days of loop records from a week ago, each with a long payload.

    One line is encoded once and only its time is filled in, so building
    the file takes seconds rather than most of a minute.
    """
    start = NOW - timedelta(days=7)
    template = _line("loop.idle", start, payload={"note": PADDING}).replace(start.isoformat(), "{at}")
    for n in range(OLD_LINES):
        yield template.replace("{at}", (start + timedelta(seconds=n)).isoformat())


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
    """A trace of about 320 MB, nearly all of it a week old, written a line at a time."""
    trace = tmp_path_factory.mktemp("large") / "follow.jsonl"
    with trace.open("w", encoding="utf-8") as out:
        out.writelines(_old_lines())
        out.writelines(_recent_lines())
    return trace


@pytest.fixture(scope="module")
def empty_trace(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """An empty trace, the baseline the large one is measured against."""
    trace = tmp_path_factory.mktemp("empty") / "follow.jsonl"
    trace.write_text("", encoding="utf-8")
    return trace


def _peak_resident_mb(script: str, trace: Path, kind: str) -> int:
    """The peak resident size, in MB, of a fresh Python process running ``script`` on ``trace``."""
    done = subprocess.run(
        [sys.executable, "-c", script + PRINT_PEAK, str(trace), kind],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr
    return int(done.stdout.split()[-1])


def _extra_peak_mb(script: str, empty: Path, large: Path) -> int:
    """How many MB the large trace adds to the peak of ``script`` over the empty trace."""
    return _peak_resident_mb(script, large, "large") - _peak_resident_mb(script, empty, "empty")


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
    assert large_trace.stat().st_size > 300_000_000
    assert _peak(lambda: escalation.escalation_probe(merge_snapshots=None)) < READER_PEAK_BYTES  # type: ignore[arg-type]
    assert _peak(lambda: TraceTail(large_trace).read(NOW)) < READER_PEAK_BYTES


def test_one_loop_cycle_peaks_at_most_150_mb_above_an_empty_trace(
    large_trace: Path, empty_trace: Path
) -> None:
    """A loop cycle's trace readers on 320 MB peak at most 150 MB above the same cycle on an empty trace."""
    assert _extra_peak_mb(LOOP_CYCLE, empty_trace, large_trace) <= EXTRA_PEAK_MB


def test_a_delivery_session_peaks_at_most_150_mb_above_an_empty_trace(
    large_trace: Path, empty_trace: Path
) -> None:
    """A session's attempt time streams 320 MB, counts the attempt that ran out, and adds at most 150 MB."""
    assert _extra_peak_mb(SESSION, empty_trace, large_trace) <= EXTRA_PEAK_MB
