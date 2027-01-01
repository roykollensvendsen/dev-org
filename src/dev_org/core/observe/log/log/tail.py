"""The journal read again only where it grew, for a view that keeps reading (issue #6400).

A live follow looked at the journal every second by reading the whole file
again; on a journal of hundreds of megabytes that kept a core busy while
nothing happened. :class:`LogTail` remembers how many bytes it has read and,
on each look, reads only the whole lines written after that point. A look
with no new lines reads and parses nothing. When the file shrank or was
replaced, it reads the whole file again from the top.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log.field_checks import LogReadRefusedError
from dev_org.core.observe.log.log.schema import LogRecord, _log_fail

if TYPE_CHECKING:
    from pathlib import Path


class LogTail:
    """Every record of one journal file, kept in memory and topped up from where it stopped."""

    def __init__(self, path: Path) -> None:
        """Nothing read yet; the first :meth:`read` reads the whole file once."""
        self.path = path
        self.offset = 0
        self.inode: int | None = None
        #: Every record read so far, oldest first, as a whole read gives them.
        self.records: list[LogRecord] = []
        #: Grows each time :attr:`records` changes, so a caller can keep what it worked out.
        self.version = 0
        #: How many lines the reads so far have parsed, for a test to count.
        self.parsed = 0

    def read(self) -> list[LogRecord]:
        """The records written since the last look, oldest first; reads only those bytes.

        After the file shrank or was replaced, every record is new again. A
        line still being written (no newline yet) waits for the next look. A
        whole line that cannot be read is a corrupt journal and raises
        :class:`~dev_org.core.observe.log.log.schema.LogError`, as a whole read does (LOG-R8).
        """
        status = self._status()
        if status is None:
            self._restart(None)
            return []
        size, inode = status
        if inode != self.inode or size < self.offset:
            self._restart(inode)
        if size <= self.offset:
            return []
        fresh, end = self._new_records(size)
        self._keep(fresh)
        self.offset = end
        return fresh

    def _status(self) -> tuple[int, int] | None:
        """The file's size and inode, or None when the journal was never written."""
        try:
            found = self.path.stat()
        except FileNotFoundError:
            return None
        except PermissionError:
            refused = "this user may not read the log store"
            raise LogReadRefusedError(refused) from None
        except OSError:
            _log_fail("the log store cannot be read")
        return found.st_size, found.st_ino

    def _restart(self, inode: int | None) -> None:
        """Forget what was read: the next read covers the file from the top."""
        if self.offset or self.records:
            self.version += 1
        self.offset = 0
        self.inode = inode
        self.records = []

    def _new_records(self, size: int) -> tuple[list[LogRecord], int]:
        """The records of the whole lines written after the offset, and the offset past them.

        Every line is parsed before the offset moves, so a corrupt line fails
        every look until it is gone, never only the first.
        """
        try:
            with self.path.open("rb") as handle:
                handle.seek(self.offset)
                chunk = handle.read(size - self.offset)
        except OSError:
            _log_fail("the log store cannot be read")
        end = chunk.rfind(b"\n") + 1
        fresh = [_record(line) for line in chunk[:end].splitlines() if line.strip()]
        self.parsed += len(fresh)
        return fresh, self.offset + end

    def _keep(self, fresh: list[LogRecord]) -> None:
        """Add the new records and keep the whole list in store order."""
        if not fresh:
            return
        self.version += 1
        fresh.sort(key=_order)
        in_order = not self.records or _order(self.records[-1]) <= _order(fresh[0])
        self.records.extend(fresh)
        if not in_order:
            self.records.sort(key=_order)


def _order(record: LogRecord) -> tuple[bool, int]:
    """The order a whole read gives: by store number, an unnumbered record last."""
    return (record.seq is None, record.seq or 0)


def _record(line: bytes) -> LogRecord:
    """One whole journal line as a record; a line that is not a record is a corrupt journal."""
    try:
        data = json.loads(line)
    except ValueError:
        _log_fail("the log store holds a line that cannot be read")
    if not isinstance(data, dict):
        _log_fail("the log store holds a line that cannot be read")
    return LogRecord.from_dict(data)
