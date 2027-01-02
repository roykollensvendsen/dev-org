"""``dev-org status`` reads a long trace in seconds and scans only what is new (issue #6750).

The status reader once tested every line of a 600 MB trace in Python on every
call and took minutes. These tests build a trace of 400,000 lines and hold the
reader to a time and a memory limit, and prove a second call scans only the
bytes the trace gained.
"""

from __future__ import annotations

import json
import time
import tracemalloc
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board.issues import status_door
from dev_org.entries.commands import status
from dev_org.entries.commands.status import gather
from dev_org.entries.commands.status.merged_today import merged_today
from dev_org.entries.commands.status.trace_kinds import STATUS_KINDS
from dev_org.foundation.state.trace_records import kind_index
from dev_org.foundation.state.trace_records.trace import records_of

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

#: The lines of the generated trace, about a quarter of the real one.
_LINES = 400_000

#: Every how many lines one record the status overview reads is written.
_EVERY = 100

#: The first read of the generated trace, index built from nothing, takes no longer.
_FIRST_READ_S = 15.0

#: A read after it, with the index in place, takes no longer.
_LATER_READ_S = 2.0

#: The reader holds no more than this above what it holds for an empty trace.
_MEMORY_MB = 150


def _line(number: int) -> str:
    """One trace line: mostly a record status does not read, every so often one it does."""
    kind = "loop.picked" if number % _EVERY == 0 else "task.progress"
    payload = {"step": number, "note": "x" * 120, "mentions": "flow.stalled"}
    return json.dumps({"event_type": kind, "task_id": f"t-GH-{number % 900}", "payload": payload})


def _write_trace(path: pathlib.Path, lines: int) -> pathlib.Path:
    """A trace of ``lines`` generated lines, each ended."""
    with path.open("w", encoding="utf-8") as handle:
        handle.writelines(_line(number) + "\n" for number in range(lines))
    return path


def _peak_mb(trace: pathlib.Path) -> tuple[float, int]:
    """The peak of memory the status reader held while reading ``trace``, and how many records it kept."""
    tracemalloc.start()
    try:
        kept = len(records_of(trace, STATUS_KINDS))
        return tracemalloc.get_traced_memory()[1] / 1024 / 1024, kept
    finally:
        tracemalloc.stop()


@pytest.mark.speed
def test_status_reader_reads_400k_lines_within_a_bound(tmp_path: pathlib.Path) -> None:
    """A trace of 400,000 lines is read within the time limits, the second time from the index."""
    trace = _write_trace(tmp_path / "follow.jsonl", _LINES)
    started = time.monotonic()
    first = records_of(trace, STATUS_KINDS)
    first_s = time.monotonic() - started
    started = time.monotonic()
    later = records_of(trace, STATUS_KINDS)
    later_s = time.monotonic() - started
    assert len(first) == _LINES // _EVERY
    assert later == first
    assert first_s < _FIRST_READ_S
    assert later_s < _LATER_READ_S


def test_status_reader_holds_400k_lines_in_150_mb(tmp_path: pathlib.Path) -> None:
    """Reading a trace of 400,000 lines, index built from nothing, holds under 150 MB more than an empty trace."""
    empty_mb, _ = _peak_mb(_write_trace(tmp_path / "empty.jsonl", 0))
    peak_mb, kept = _peak_mb(_write_trace(tmp_path / "follow.jsonl", _LINES))
    assert kept == _LINES // _EVERY
    assert peak_mb - empty_mb < _MEMORY_MB


def test_a_later_read_scans_only_what_the_trace_gained(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After the first read, the next one scans from where the index ended and still finds the new record."""
    trace = _write_trace(tmp_path / "follow.jsonl", 5_000)
    records_of(trace, STATUS_KINDS)
    indexed_to = trace.stat().st_size
    scanned_from: list[int] = []
    real_index_block = kind_index._index_block

    def spy(block: bytes, start: int, *rest: object) -> None:
        scanned_from.append(start)
        real_index_block(block, start, *rest)  # type: ignore[arg-type]

    monkeypatch.setattr(kind_index, "_index_block", spy)
    with trace.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"event_type": "loop.paused", "reason": "disk"}) + "\n")
    found = records_of(trace, STATUS_KINDS)
    assert scanned_from == [indexed_to]
    assert found[-1] == {"event_type": "loop.paused", "reason": "disk"}


def test_an_unended_last_line_and_a_rotated_trace_are_read(tmp_path: pathlib.Path) -> None:
    """A last line not yet ended is read, and a trace replaced by a new one is indexed again."""
    trace = tmp_path / "follow.jsonl"
    trace.write_text(json.dumps({"event_type": "loop.started"}), encoding="utf-8")
    assert records_of(trace, STATUS_KINDS) == [{"event_type": "loop.started"}]
    _write_trace(trace, 300)
    assert len(records_of(trace, STATUS_KINDS)) == 3
    trace.write_text(json.dumps({"type": "loop.stopped", "at": 1}) + "\n", encoding="utf-8")
    assert records_of(trace, STATUS_KINDS) == [{"type": "loop.stopped", "at": 1}]


def test_reading_the_trace_writes_no_file(tmp_path: pathlib.Path) -> None:
    """The index lives in memory: reading leaves the trace's folder as it was, and a fresh run scans again."""
    trace = _write_trace(tmp_path / "follow.jsonl", 500)
    assert len(records_of(trace, STATUS_KINDS)) == 5
    kind_index.forget()
    assert len(records_of(trace, STATUS_KINDS)) == 5
    assert sorted(path.name for path in tmp_path.iterdir()) == ["follow.jsonl"]


def test_todays_merges_come_from_the_trace_records() -> None:
    """A ``pr.merged`` record since midnight names its issue; yesterday's and other kinds do not."""
    now = datetime(2027, 1, 2, 12, 0, tzinfo=UTC).astimezone()
    records: list[dict[str, object]] = [
        {"event_type": "pr.merged", "occurred_at": now.isoformat(), "payload": {"issue": "6757"}},
        {"event_type": "pr.merged", "occurred_at": now.isoformat(), "task_id": "t-GH-12", "payload": {}},
        {
            "event_type": "pr.merged",
            "occurred_at": (now - timedelta(days=2)).isoformat(),
            "payload": {"issue": "1"},
        },
        {"event_type": "loop.picked", "occurred_at": now.isoformat(), "payload": {"issue": "2"}},
    ]
    assert merged_today(records, now) == {"6757", "12"}


class _Log:
    """A durable log that counts its reads; every task has one attempt, which ended an hour ago."""

    def __init__(self, tasks: int, now: datetime) -> None:
        self.now = now
        self.tasks = [SimpleNamespace(id=f"t-GH-{n}", external_id=str(n)) for n in range(tasks)]
        self.task_reads = 0
        self.attempt_reads = 0

    def all_tasks(self) -> list[SimpleNamespace]:
        return self.tasks

    def attempts_for_task(self, task_id: str) -> list[SimpleNamespace]:
        ended = self.now - timedelta(hours=1 if task_id == "t-GH-0" else 30)
        return [SimpleNamespace(id=f"a-{task_id}", status="completed", started_at=ended, ended_at=ended)]

    def events_for_task(self, _task_id: str) -> list[object]:
        self.task_reads += 1
        return []

    def events_for_attempt(self, _attempt_id: str) -> list[object]:
        self.attempt_reads += 1
        return []


def test_todays_endings_read_only_the_attempts_that_ended_today() -> None:
    """Of 500 tasks, one ended today: its attempt's events are read once, and no task's events at all."""
    now = datetime(2027, 1, 2, 12, 0, tzinfo=UTC).astimezone()
    log = _Log(500, now)
    endings = gather._today_endings(log, frozenset(), now=now, merged={"900"})  # type: ignore[arg-type]
    assert endings["merged"] == {"0", "900"}
    assert (log.task_reads, log.attempt_reads) == (0, 1)


def test_the_flow_row_reads_the_index_status_built(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Status asks for the FLOW row's event types too, so that row scans no byte of the trace again."""
    trace = _write_trace(tmp_path / "follow.jsonl", 500)
    records_of(trace, STATUS_KINDS)
    scanned: list[int] = []
    monkeypatch.setattr(kind_index, "_index_block", lambda _block, start, *_rest: scanned.append(start))
    status_door.flow_lines(trace)
    assert scanned == []


def test_status_reads_the_board_while_it_reads_the_trace(monkeypatch: pytest.MonkeyPatch) -> None:
    """The board's wait on GitHub and the trace read overlap, so the slower sets the time, not the sum."""
    wait_s = 0.6

    def slow_board(_repo: str) -> list[object]:
        time.sleep(wait_s)
        return []

    def slow_records(_path: object, _kinds: object) -> list[dict[str, object]]:
        time.sleep(wait_s)
        return []

    monkeypatch.setattr(status, "_board", slow_board)
    monkeypatch.setattr(status, "records_of", slow_records)

    def overview(records: list[object], repo: str, *, board: Callable[[str], list[object]]) -> object:
        return records, board(repo)

    monkeypatch.setattr(status, "read_overview", overview)
    started = time.monotonic()
    assert vars(status)["_read_side_by_side"]("o/r") == ([], [])
    assert time.monotonic() - started < 1.8 * wait_s
