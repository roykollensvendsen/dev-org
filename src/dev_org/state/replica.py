"""Copy the hub's log to a second place as it is written (DEL-R60).

ADR-DEV-030 and DEL-R60: a hub's log is copied to another place as it is
written, so a machine that vanishes does not take the log with it. This
module owns that copy and nothing else:

- :class:`ReplicaLog` wraps the hub's own log store (:class:`FileLogStore`)
  and appends every event to a second file the moment the store has written
  it, in the same shape and order, so the second place is a real copy of the
  log for every event.
- :func:`reconstruct_from_replica` rebuilds a log store from such a copy.
  The copy holds exactly the lines the store wrote, in order, so the store
  is always a prefix of it; the lines the copy holds beyond the store's
  current length are appended again. Running it twice never duplicates an
  event, and it never deletes anything.

The mirror follows the A28 measurement pattern: a second place that cannot
be written is counted on :attr:`ReplicaLog.mirror_failures` and never fails
the append, because a logging failure must not stop the delivery it reports
on (LOG-R6's best-effort rule, the ``#501/#502`` pattern).

The record shape this module copies is the log's own contract in
``dev_org.core.log``; the composition root chooses the concrete store
(ADR-DEV-012) and hands it to the wrapper.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dev_org.core.log import FileLogStore, LogRecord

#: The one setting that names the second place: a folder whose
#: ``events.jsonl`` is the copy of the log's store file (DEL-R60). The
#: composition root reads it, the way it reads ``DEVORG_LOG_DIR``.
REPLICA_ENV = "DEVORG_LOG_REPLICA"

#: The replica's file inside the second place: one record per line, in order.
REPLICA_FILENAME = "events.jsonl"


class ReplicaLog:
    """A log store that copies each written event to a second place.

    ``store`` is the hub's own log store; ``place`` names the second place.
    Each call to :meth:`append` writes to the real store first, then appends
    the stored record (with its sequence and recorded time) to the second
    place's ``events.jsonl`` in the same order, so the two files can be
    compared line for line. Reads and the kept-events path belong to the
    real store; :attr:`mirror_failures` counts a second place that refused a
    write, so the caller can see the copy stopped without the log stopping.
    """

    def __init__(self, store: FileLogStore, place: str | Path | None = None) -> None:
        """Bind the wrapper to the real store and the second place."""
        self.store = store
        self.place = Path(place).expanduser() if place is not None else None
        #: Writes the second place refused; the hub's own work went on (A28).
        self.mirror_failures = 0

    @property
    def replica_path(self) -> Path | None:
        """The copy file inside the second place, or None when none is set."""
        return self.place / REPLICA_FILENAME if self.place is not None else None

    @property
    def store_path(self) -> Path:
        """The real store's file (the log's own place, LOG-R2)."""
        return self.store.store_path

    @property
    def kept_path(self) -> Path:
        """The file events are kept in while the real store cannot be written."""
        return self.store.kept_path

    @property
    def torn_tail_dropped(self) -> bool:
        """Whether the real store's last read skipped a torn tail (LOG-R32)."""
        return self.store.torn_tail_dropped

    def append(self, record: LogRecord) -> LogRecord:
        """Store the record and copy it to the second place as it is written.

        The real store numbers and records the event first; the recorded
        line is then appended to the copy. The copy is the log's second
        place: an event that reaches the store reaches it too, unless the
        second place refused the write, which is counted, never raised.
        """
        stored = self.store.append(record)
        self._mirror(stored)
        return stored

    def _mirror(self, stored: LogRecord) -> None:
        """Append one stored record's line to the second place (best-effort)."""
        path = self.replica_path
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(f"{stored.to_json_line()}\n")
        except OSError:
            self.mirror_failures += 1

    def read_all(self) -> list[LogRecord]:
        """Every stored record, oldest first, through the real store."""
        return self.store.read_all()

    def kept_records(self) -> list[LogRecord]:
        """Every record kept while the store could not be written."""
        return self.store.kept_records()

    def flush_kept(self) -> int:
        """Write the kept events to the real store, then empty the kept file."""
        return self.store.flush_kept()


def reconstruct_from_replica(replica: str | Path, store_path: str | Path) -> int:
    """Rebuild ``store_path`` from the second copy; return events appended.

    The second copy holds exactly the lines the store wrote, in order, so
    the store is always a prefix of it. Every line the copy holds beyond the
    store's current length is the history a lost machine took with it and is
    appended again in the same order, so a fresh hub's log becomes the old
    hub's log. The command is idempotent — a store that already holds the
    copy gains nothing — and never deletes. A missing copy or a copy no
    longer than the store appends nothing.
    """
    copy = Path(replica).expanduser()
    target = Path(store_path).expanduser()
    if not copy.is_file():
        return 0
    copy_lines = _whole_lines(copy.read_text(encoding="utf-8"))
    existing = _whole_lines(target.read_text(encoding="utf-8")) if target.is_file() else []
    if len(existing) >= len(copy_lines):
        return 0
    missing = copy_lines[len(existing) :]
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write("".join(f"{line}\n" for line in missing))
    return len(missing)


def _whole_lines(text: str) -> list[str]:
    """The complete lines of a log file; a torn tail is left out (LOG-R32).

    A final fragment with no trailing newline is what a kill mid-append
    leaves; the events before it are complete and the fragment is not a
    record to trust, so reconstruction stops at the last complete line.
    """
    if not text:
        return []
    if not text.endswith("\n"):
        newline_at = text.rfind("\n")
        if newline_at == -1:
            return []
        text = text[:newline_at]
    return text.splitlines()


__all__ = ["REPLICA_ENV", "REPLICA_FILENAME", "ReplicaLog", "reconstruct_from_replica"]
