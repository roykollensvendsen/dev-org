"""A hub's log copied to a second place as it is written (DEL-R60, t-GH-913).

A hub's log is its only record of what it did (LOG-R1); if the hub's
machine vanishes, the log goes with it. ADR-DEV-030 asks that the log be
copied to another place as it is written, so the state can be rebuilt
from the copy. This module owns that copy, as plain file work on two
folders; the caller (the composition root) says where the copy lives.

- :class:`CopiedLogStore` is the log store that, after every append,
  brings the copy folder's ``events.jsonl`` up to the store's lines. A
  copy that cannot be written never fails the store write: it warns once
  and the missed lines arrive with the next append that reaches it.
- :func:`restore_from_copy` writes the store back from the copy, adding
  only what the store lacks, and refuses when the store holds a record
  the copy does not.

The copy is only ever extended, never rewritten: when the copy is not a
prefix of the store, the copy is left alone and the store write warns, so
a fresh store after a loss can never overwrite the history in the copy.
"""

from __future__ import annotations

import fcntl
import sys
from typing import TYPE_CHECKING

from dev_org.core.log import STORE_FILENAME, FileLogStore

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime
    from pathlib import Path

    from dev_org.core.log import LogRecord


def _whole_lines(data: bytes) -> bytes:
    """The bytes up to and including the last complete line (LOG-R32)."""
    if not data or data.endswith(b"\n"):
        return data
    return data[: data.rfind(b"\n") + 1]


def _read(path: Path) -> bytes:
    """A file's whole lines, or nothing when the file does not exist."""
    if not path.exists():
        return b""
    return _whole_lines(path.read_bytes())


def _append_bytes(path: Path, data: bytes) -> None:
    """Append ``data`` to ``path`` under the exclusive lock, creating it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        handle.write(data)
        handle.flush()


def _warn(message: str) -> None:
    sys.stderr.write(f"warning: {message}\n")


class CopiedLogStore(FileLogStore):
    """The log store that keeps a copy of its lines in a second folder."""

    def __init__(
        self,
        place: str | Path | None,
        copy: Path,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """Bind the store to ``place`` and its copy to the folder ``copy``."""
        super().__init__(place, clock=clock)
        self.copy = copy

    @property
    def copy_path(self) -> Path:
        """The copy's events file."""
        return self.copy / STORE_FILENAME

    def append(self, record: LogRecord) -> LogRecord:
        """Store one record, then bring the copy up to the store's lines."""
        stored = super().append(record)
        self.sync_copy()
        return stored

    def flush_kept(self) -> int:
        """Write the kept events to the store, then bring the copy up to it."""
        written = super().flush_kept()
        if written:
            self.sync_copy()
        return written

    def sync_copy(self) -> bool:
        """Append to the copy the store lines it lacks; warn once on failure.

        Returns True when the copy holds exactly the store's lines after.
        """
        try:
            store = _read(self.store_path)
            self.copy.mkdir(parents=True, exist_ok=True)
            with self.copy_path.open("a+b") as handle:
                # Compare and append under one lock, so two writers never both add a tail.
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                handle.seek(0)
                copy = _whole_lines(handle.read())
                if not store.startswith(copy):
                    _warn(f"the log copy at {self.copy_path} does not match the store; it was left unchanged")
                    return False
                if len(store) > len(copy):
                    handle.write(store[len(copy) :])
                    handle.flush()
        except OSError as error:
            _warn(f"the log copy at {self.copy_path} cannot be written ({error.strerror or error})")
            return False
        return True


def restore_from_copy(store_path: Path, copy_path: Path) -> int | None:
    """Write the store back from the copy; how many lines were added.

    Returns None, changing nothing, when the store holds a line the copy
    lacks. A store that already holds every copy line gains nothing, so a
    second run adds nothing.
    """
    store = _read(store_path)
    copy = _read(copy_path)
    if not copy.startswith(store):
        return None
    missing = copy[len(store) :]
    if missing:
        _append_bytes(store_path, missing)
    return missing.count(b"\n")
