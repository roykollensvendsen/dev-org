"""The trace's records of the last few hours, read from the end of the file (issue #6664).

A loop step that asks "what happened lately" used to read the whole trace,
which passes 600 MB, and held several gigabytes of records every cycle. The
trace is appended in time order, so this reads blocks backwards from the end
until a block starts before the wanted moment, and parses only that tail.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.foundation.state.trace_records.trace import parse_line

if TYPE_CHECKING:
    import pathlib

#: How much of the file one step back reads.
BLOCK = 1 << 20
#: Writers from several processes can land a little out of order; read this much further back.
SLACK = timedelta(minutes=30)


def read_trace_since(path: pathlib.Path, since: datetime) -> list[dict[str, object]]:
    """The trace's records from ``since`` on, oldest first; empty on a missing trace.

    A record without a readable time inside the read tail is kept, as the
    whole-file readers kept it.
    """
    try:
        tail = _tail_bytes(path, since - SLACK)
    except OSError:
        return []
    found = (parse_line(line) for line in tail.splitlines())
    return [r for r in found if r is not None and not _before(r, since)]


def _tail_bytes(path: pathlib.Path, since: datetime) -> bytes:
    """The whole lines at the end of the file that reach back past ``since``."""
    blocks: list[bytes] = []
    with path.open("rb") as handle:
        start = handle.seek(0, 2)
        while start > 0:
            step = max(0, start - BLOCK)
            handle.seek(step)
            blocks.append(handle.read(start - step))
            start = step
            if start and _starts_before(blocks[-1], since):
                break
    tail = b"".join(reversed(blocks))
    return tail[tail.find(b"\n") + 1 :] if start else tail


def _starts_before(block: bytes, since: datetime) -> bool:
    """Whether the first whole, timed line of a block is older than ``since``."""
    for line in block.split(b"\n")[1:-1]:
        record = parse_line(line)
        moment = _moment(record) if record is not None else None
        if moment is not None:
            return moment < since
    return False


def _before(record: dict[str, object], since: datetime) -> bool:
    moment = _moment(record)
    return moment is not None and moment < since


def _moment(record: dict[str, object]) -> datetime | None:
    raw = record.get("occurred_at")
    if not isinstance(raw, str):
        return None
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
