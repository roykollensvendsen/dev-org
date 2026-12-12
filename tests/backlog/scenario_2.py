"""The fault injected: a torn (non-JSON) line precedes the loop's trace.

A crash can leave the loop's JSONL recovery trace with a torn final line. A
loop that refused to read its own trace would stop dead -- and on a night one
torn trace line preceded a loop that silently stopped. The loop must keep
running and recording a complete, well-formed event trail beside a torn line,
and the trace reader must skip the malformed line rather than fail on it.
This scenario seeds a torn line in the trace file before the loop runs, then
asserts the loop still picked and delivered, and that the trace read back
holds the full trail with the torn line skipped.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from tests.backlog.runner import Trail

from tests.backlog.runner import build_backlog, read_trace

NAME = "a torn trace line does not stop the loop"

#: A slice body that follows the grammar, ready to be labelled ``ready``.
SLICE_BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)


def build(board_dir: Path) -> None:
    """Write one ready issue and a torn trace line beside the board folder."""
    build_backlog(
        [
            {
                "external_id": "9",
                "title": "deliver me",
                "state": "Open",
                "labels": ["type:delivery", "prio:1", "ready"],
                "body": SLICE_BODY,
            }
        ],
        board_dir,
    )
    # A crash left a torn last line in the trace: not valid JSON, no newline.
    trace_path = board_dir / "trace.jsonl"
    trace_path.write_text('{"event": "loop.started", "payload": {"interval_s": 60}\n', encoding="utf-8")


def assert_trail(trail: Trail) -> None:
    """Assert the loop delivered despite the torn trace line, trail intact."""
    assert trail.delivered() == ["9"], "the loop must deliver even beside a torn trace line"
    assert trail.picked() == ["9"]


def assert_trace(board_dir: Path) -> None:
    """Assert a well-formed reader skips the torn line and keeps the events."""
    records = read_trace(board_dir / "trace.jsonl")
    events = [record for record in records if record.get("event") == "loop.picked"]
    # The torn line never reached the readable trail; the loop's events did.
    assert all(isinstance(record.get("payload"), dict) for record in records)
    assert len(events) == 1
    assert events[0]["payload"]["external_id"] == "9"
