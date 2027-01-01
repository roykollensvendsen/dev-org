"""No command holds every trace record in memory (issue #6718).

The trace passes 600 MB. ``read_trace`` and ``read_trace_records`` parse all of it
into one list, so only a test may call them; a command streams ``iter_trace``
or reads only the event types it needs with ``records_of``.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from dev_org.foundation.state.trace_records import trace

SRC = Path(__file__).resolve().parents[1] / "src" / "dev_org"
WHOLE = re.compile(r"\bread_trace(_records)?\(")


def _callers() -> set[str]:
    """Every source file outside the tests that calls a whole-trace reader."""
    found = set()
    for path in SRC.rglob("*.py"):
        if "tests" in path.parts or path.name == "trace.py":
            continue
        text = path.read_text(encoding="utf-8")
        # The quality module's own ``read_trace`` streams; only the trace module's readers hold a list.
        if WHOLE.search(text) and ("trace_records" in text or "commands.diagnose import" in text):
            found.add(path.relative_to(SRC).as_posix())
    return found


def test_no_command_calls_a_whole_trace_reader() -> None:
    assert _callers() == set()


def test_records_naming_keeps_only_the_lines_that_name_the_text(tmp_path: Path) -> None:
    path = tmp_path / "follow.jsonl"
    rows = [{"task_id": "t-GH-12"}, {"task_id": "t-GH-99"}, {"attempt_id": "a-t-GH-12-x"}]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows) + "{GH-12 broken\n", encoding="utf-8")
    assert trace.records_naming(path, "GH-12") == [rows[0], rows[2]]
    assert trace.records_naming(tmp_path / "missing.jsonl", "GH-12") == []


def test_the_emptiness_check_reads_one_record(tmp_path: Path) -> None:
    path = tmp_path / "follow.jsonl"
    path.write_text('{"event_type": "loop.started"}\nnot json\n' + "x" * 10, encoding="utf-8")
    assert trace.has_records(path)
    assert not trace.has_records(tmp_path / "missing.jsonl")


def test_records_of_keeps_only_the_named_types(tmp_path: Path) -> None:
    path = tmp_path / "follow.jsonl"
    rows = [{"event_type": "loop.started"}, {"event_type": "session.usage"}, {"type": "loop.paused"}]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows) + "{broken\n", encoding="utf-8")
    assert trace.records_of(path, {"loop.started", "loop.paused"}) == [rows[0], rows[2]]


_STATUS_RUN = """
import sys, resource
from pathlib import Path
from dev_org.entries.commands.status.trace_kinds import STATUS_KINDS
from dev_org.foundation.state.trace_records.trace import records_of
records = records_of(Path(sys.argv[1]), STATUS_KINDS)
print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024, len(records))
"""


def _peak_mb(path: Path) -> tuple[int, int]:
    """The peak resident size in MB of a process that reads the status records of ``path``."""
    done = subprocess.run(
        [sys.executable, "-c", _STATUS_RUN, str(path)], capture_output=True, text=True, check=True
    )
    peak, count = done.stdout.split()
    return int(peak), int(count)


def _large_trace(path: Path, lines: int) -> None:
    """A trace of ``lines`` busy records, with a loop start every thousandth line."""
    busy = json.dumps({"event_type": "session.usage", "task_id": "t-GH-1", "payload": {"text": "y" * 400}})
    start = json.dumps({"event_type": "loop.started", "payload": {"pid": 1}})
    with path.open("w", encoding="utf-8") as out:
        for index in range(lines):
            out.write((start if index % 1000 == 0 else busy) + "\n")


def test_status_reads_a_large_trace_within_150_mb(tmp_path: Path) -> None:
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    large = tmp_path / "large.jsonl"
    _large_trace(large, 400_000)
    base, _ = _peak_mb(empty)
    peak, count = _peak_mb(large)
    assert count == 400
    assert peak - base <= 150
