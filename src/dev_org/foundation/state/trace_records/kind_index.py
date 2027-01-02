"""Where each event type was written in the trace, held in memory so a reader scans only what is new.

Issue #6750.

A reader of a few event types, such as ``dev-org status``, used to test every
line of a 600 MB trace in Python on every call. This finds the lines of the
types asked for with one regular-expression search per large block of bytes,
and keeps the byte offset of each, and how far the trace was scanned, in memory
for the run. A later call in the same run scans only the bytes added since,
and reads the indexed lines by seeking to them. A trace that was rotated or cut
short is scanned again from the start.

The index is never written to disk: ``status`` and ``health`` are read-only
commands and must leave no file behind (``tests/test_health_one_screen.py``).
"""

from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, BinaryIO

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Collection, Iterable

#: How many bytes from the start of the trace tell one trace from a rotated one.
_HEAD = 512

#: How much of the trace one scan step holds at once.
_CHUNK = 8 * 1024 * 1024


@dataclass
class KindIndex:
    """The offsets of the lines of some event types, up to ``end`` bytes into the trace."""

    head: bytes
    kinds: frozenset[str]
    end: int = 0
    offsets: dict[str, list[int]] = field(default_factory=dict)

    def lines_of(self, kinds: Collection[str]) -> list[int]:
        """The offsets of every indexed line of ``kinds``, in the order written."""
        return sorted(offset for kind in kinds for offset in self.offsets.get(kind, ()))


#: The indexes of this run, one for each trace read, by the trace's path.
_INDEXES: dict[str, KindIndex] = {}

#: One reader at a time moves an index on, since the loop reads from more than one thread.
_LOCK = threading.Lock()


def kind_offsets(trace: pathlib.Path, kinds: Collection[str]) -> tuple[list[int], int]:
    """The offsets of the trace's lines of ``kinds``, and where the indexed part ends.

    The bytes past the returned end are a last line still being written; the
    caller reads them itself. A trace that cannot be read has no lines.
    """
    with _LOCK:
        return _offsets_locked(trace, kinds)


def _offsets_locked(trace: pathlib.Path, kinds: Collection[str]) -> tuple[list[int], int]:
    """:func:`kind_offsets` while the lock is held."""
    try:
        with trace.open("rb") as handle:
            head = handle.read(_HEAD)
            index = _current_index(str(trace), head, frozenset(kinds), os.fstat(handle.fileno()).st_size)
            _scan(handle, index)
    except OSError:
        return [], 0
    _INDEXES[str(trace)] = index
    return index.lines_of(kinds), index.end


def forget() -> None:
    """Drop every index of this run, so the next read scans each trace from the start."""
    with _LOCK:
        _INDEXES.clear()


def _current_index(key: str, head: bytes, kinds: frozenset[str], size: int) -> KindIndex:
    """The index kept for this trace when it still fits it and these kinds, else a new empty one."""
    kept = _INDEXES.get(key)
    if kept is None or kept.head != head[: len(kept.head)] or kept.end > size:
        # New, rotated, or cut short: nothing indexed can be trusted.
        return KindIndex(head=head, kinds=kinds)
    if not kinds <= kept.kinds:
        # A new kind was asked for: scan again for it and for every kind kept before.
        return KindIndex(head=head, kinds=kept.kinds | kinds)
    kept.head = head
    return kept


def _scan(reader: BinaryIO, index: KindIndex) -> None:
    """Index every whole line from ``index.end`` on, a chunk at a time, and move the end past them."""
    names = _type_pattern(index.kinds)
    reader.seek(index.end)
    rest = b""
    while chunk := reader.read(_CHUNK):
        block = rest + chunk
        whole = block.rfind(b"\n") + 1
        start = index.end
        _index_block(block[:whole], start, names, index)
        index.end = start + whole
        rest = block[whole:]


def _index_block(block: bytes, start: int, names: re.Pattern[bytes], index: KindIndex) -> None:
    """Record the lines of ``block`` (whole lines, at ``start`` in the trace) whose type is indexed."""
    for line_start in sorted(_candidate_lines(block, names)):
        line_end = block.find(b"\n", line_start)
        kind = _kind_of(block[line_start:line_end])
        if kind in index.kinds:
            index.offsets.setdefault(kind, []).append(start + line_start)


def _type_pattern(kinds: Iterable[str]) -> re.Pattern[bytes]:
    """A type field that holds one of ``kinds``: ``"event_type": "x"`` or an older ``"type": "x"``.

    Only a name written as a type is a candidate, so a line that merely mentions
    one, such as a lesson's text, is never parsed.
    """
    names = b"|".join(re.escape(kind.encode()) for kind in sorted(kinds))
    return re.compile(rb'type" ?: ?"(?:' + names + rb')"')


def _candidate_lines(block: bytes, names: re.Pattern[bytes]) -> set[int]:
    """Where each line that holds one of the type fields starts, found by one search of the block."""
    return {block.rfind(b"\n", 0, found.start()) + 1 for found in names.finditer(block)}


def _kind_of(line: bytes) -> str | None:
    """The event type one trace line holds, or None when it is not a record."""
    try:
        record = json.loads(line.decode("utf-8", errors="replace"))
    except ValueError:
        return None
    if not isinstance(record, dict):
        return None
    kind = record.get("event_type") or record.get("type")
    return kind if isinstance(kind, str) else None
