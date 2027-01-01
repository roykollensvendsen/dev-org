"""Where each event type was written in the trace, kept beside it so a reader scans only what is new.

Issue #6750.

A reader of a few event types, such as ``dev-org status``, used to test every
line of a 600 MB trace in Python on every call. This keeps a small index file
next to the trace: the byte offset of each line of the types asked for, and how
far the trace was scanned. The next call scans only the bytes added since, and
reads the indexed lines by seeking to them. A trace that was rotated or cut
short is scanned again from the start.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, BinaryIO

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Collection, Iterable

#: The index lives beside the trace under the trace's own name and this ending.
INDEX_SUFFIX = ".kinds.json"

#: The shape of the index file; an index of another shape is thrown away.
_VERSION = 1

#: How many bytes from the start of the trace tell one trace from a rotated one.
_HEAD = 512

#: How much of the trace one scan step holds at once.
_CHUNK = 8 * 1024 * 1024


@dataclass
class KindIndex:
    """The offsets of the lines of some event types, up to ``end`` bytes into the trace."""

    head: str
    kinds: frozenset[str]
    end: int = 0
    offsets: dict[str, list[int]] = field(default_factory=dict)

    def lines_of(self, kinds: Collection[str]) -> list[int]:
        """The offsets of every indexed line of ``kinds``, in the order written."""
        return sorted(offset for kind in kinds for offset in self.offsets.get(kind, ()))


def index_path(trace: pathlib.Path) -> pathlib.Path:
    """The index file that belongs to ``trace``."""
    return trace.with_name(trace.name + INDEX_SUFFIX)


def kind_offsets(trace: pathlib.Path, kinds: Collection[str]) -> tuple[list[int], int]:
    """The offsets of the trace's lines of ``kinds``, and where the indexed part ends.

    The bytes past the returned end are a last line still being written; the
    caller reads them itself. A trace that cannot be read has no lines.
    """
    try:
        with trace.open("rb") as handle:
            index = _current_index(trace, handle.read(_HEAD).hex(), frozenset(kinds))
            if index.end > os.fstat(handle.fileno()).st_size:
                # Cut short under the same first bytes: nothing indexed can be trusted.
                index = KindIndex(head=index.head, kinds=index.kinds)
            before = index.end
            _scan(handle, index)
    except OSError:
        return [], 0
    if index.end != before:
        _save(trace, index)
    return index.lines_of(kinds), index.end


def _current_index(trace: pathlib.Path, head: str, kinds: frozenset[str]) -> KindIndex:
    """The stored index when it still fits this trace and these kinds, else a new empty one."""
    stored = _load(trace)
    if stored is None or stored.head != head:
        return KindIndex(head=head, kinds=kinds)
    if kinds <= stored.kinds:
        return stored
    # A new kind was asked for: scan again for it and for every kind kept before.
    return KindIndex(head=head, kinds=stored.kinds | kinds)


def _load(trace: pathlib.Path) -> KindIndex | None:
    """The index stored beside the trace, or None when there is none or it cannot be read."""
    try:
        data = json.loads(index_path(trace).read_text(encoding="utf-8"))
        if data.get("version") != _VERSION:
            return None
        offsets = {str(kind): [int(at) for at in ats] for kind, ats in data["offsets"].items()}
        return KindIndex(str(data["head"]), frozenset(data["kinds"]), int(data["end"]), offsets)
    except OSError, ValueError, KeyError, TypeError, AttributeError:
        return None


def _save(trace: pathlib.Path, index: KindIndex) -> None:
    """Store the index beside the trace in one step; a trace in a folder it cannot write to keeps none."""
    data = {
        "version": _VERSION,
        "head": index.head,
        "kinds": sorted(index.kinds),
        "end": index.end,
        "offsets": index.offsets,
    }
    target = index_path(trace)
    partial = target.with_name(f"{target.name}.{os.getpid()}.part")
    try:
        partial.write_text(json.dumps(data), encoding="utf-8")
        partial.replace(target)
    except OSError:
        partial.unlink(missing_ok=True)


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
