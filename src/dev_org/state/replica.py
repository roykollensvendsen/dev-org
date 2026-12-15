"""A hub's log copy: every record mirrored to a second place as written (DEL-R60).

The first proof of ADR-DEV-030: a hub for one project keeps its own log on
its own machine, so the laptop never stops it. But a log on one machine is a
single point of failure, so this module gives the hub's log a second copy.
:class:`LogReplica` wraps the primary :class:`~dev_org.core.log.FileLogStore`
and, on every :meth:`append`, writes the stored record to a second file as
it was written. The second copy is plain and independent: it holds the same
``dev-org.event.v1`` lines the primary store holds, so it can be read and
rebuilt even after the machine that held the primary is gone.

The copy is best-effort (A28): a failure to write the second file never
fails the primary log write, which stays the authoritative record. The
primary keeps its exact ordering and numbering; the copy mirrors each
stored line whole.

:meth:`rebuild` is what ``dev-org reconstruct`` calls to bring a hub's log
back from the copy after the primary was lost: it re-appends every record
the copy holds whose event id is not already in the primary, so it is
idempotent and only ever adds.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
from pathlib import Path

from dev_org.core.log import FileLogStore, LogError, LogRecord

#: The file inside a replica folder that holds the copied records.
REPLICA_FILENAME = "events.jsonl"

#: The one hub-manifest file, under the config folder, naming the hub's one
#: project, its log store and its log copy (DEL-R9, ADR-DEV-030). ``init
#: --hub`` writes it; ``reconstruct`` reads it to know where the hub's log
#: was and where its copy is.
HUB_MANIFEST_FILENAME = "hub.json"

#: The envelope name every hub manifest carries, so a reader can tell the
#: document apart from anything else it meets.
HUB_MANIFEST_SCHEMA = "dev-org.hub-manifest.v1"

#: The folder the hub keeps its replica in, named by the state folder's log
#: sibling so the two copies can never be confused (ADR-DEV-030 says a hub's
#: log is copied to *another place*; the replica folder is that place).
REPLICA_DIRNAME = "log-replica"


class ReplicaCopyError(LogError):
    """The second copy could not be read or written."""


class LogReplica:
    """Mirror a primary log store to a second file as records are written.

    ``store`` is the hub's authoritative log store; ``replica_path`` is the
    second file every stored record is copied to as it is written. A write
    to the primary is never undone by a failed copy: the copy is best-effort
    (A28), and the primary stays authoritative.
    """

    def __init__(self, store: FileLogStore, replica_path: str | Path) -> None:
        """Bind the mirror to the primary store and the second file's path."""
        self.store = store
        self.replica_path = Path(replica_path)

    # ------------------------------------------------------------------
    # Writing: copy each stored record to the second place as it is written
    # ------------------------------------------------------------------

    def append(self, record: LogRecord) -> LogRecord:
        """Store one record in the primary, then copy it to the second file.

        Returns the stored record (with its number and arrival time), exactly
        as the primary kept it. The copy append is best-effort: if the second
        file cannot be written the primary write stands and the caller is told
        nothing, because the log's authoritative copy is the primary (A28).
        """
        stored = self.store.append(record)
        with contextlib.suppress(OSError):
            # A failed copy never undoes the primary write (A28): the record is
            # still in the authoritative log; the next reconstruct run retries
            # from whatever the copy already holds.
            self._copy(stored)
        return stored

    def _copy(self, stored: LogRecord) -> None:
        """Append one stored record's line to the second file (best effort)."""
        self.replica_path.parent.mkdir(parents=True, exist_ok=True)
        with self.replica_path.open("a", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            handle.write(f"{stored.to_json_line()}\n")

    # ------------------------------------------------------------------
    # Reading and rebuilding from the copy
    # ------------------------------------------------------------------

    def replica_records(self) -> list[LogRecord]:
        """Every record the second file holds, oldest first.

        The second file carries the same ``seq`` the primary assigned, so the
        records come back in the same order the mirror copied them.
        """
        if not self.replica_path.exists():
            return []
        try:
            raw = self.replica_path.read_text(encoding="utf-8")
        except OSError as error:
            msg = "the hub's log copy cannot be read"
            raise ReplicaCopyError(msg) from error
        records: list[LogRecord] = []
        for line in raw.splitlines():
            if not line.strip():
                continue
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if isinstance(data, dict):
                records.append(LogRecord.from_dict(data))
        records.sort(key=lambda r: r.seq or 0)
        return records

    def rebuild(self) -> int:
        """Bring the primary log back from the copy; return how many it added.

        Every record the second file holds whose event id is not already in
        the primary store is appended into it, so running it again never
        duplicates an event already there (idempotent, exactly as
        ``reconstruct`` demands). Appending reassigns the primary's own
        numbers, so the rebuilt store is internally consistent again.
        """
        present = {record.event_id for record in self.store.read_all()}
        added = 0
        for record in self.replica_records():
            if record.event_id in present:
                continue
            self.store.append(record)
            present.add(record.event_id)
            added += 1
        return added


def replica_dir(state_dir: str | Path) -> Path:
    """The folder a hub keeps its log copy in, under the state folder.

    The name is the state folder's *log sibling with its own clear name*, so
    the copy lives in a second place that can never be mistaken for the live
    log (DEL-R60 copies the log to another place; this is that place).
    """
    return Path(state_dir) / REPLICA_DIRNAME


def replica_path(state_dir: str | Path) -> Path:
    """The second file a hub's log is copied into, under the state folder."""
    return replica_dir(state_dir) / REPLICA_FILENAME


def hub_manifest_path(config_dir: str | Path) -> Path:
    """The one hub-manifest file, under the config folder (DEL-R9)."""
    return Path(config_dir) / HUB_MANIFEST_FILENAME


def write_hub_manifest(*, config_dir: str | Path, log_dir: str | Path, project: str) -> dict[str, str]:
    """Write the hub manifest and return it, ready for reader and hub.

    The manifest names the hub's one project and the two places its log lives
    (``init --hub`` calls this). The log store and its copy are both named so
    a later process on any machine knows where the hub's history is kept.
    """
    log_dir_path = Path(log_dir)
    manifest: dict[str, str] = {
        "schema": HUB_MANIFEST_SCHEMA,
        "project": project,
        "log": str(Path(log_dir_path) / "log"),
        "replica": str(replica_path(log_dir_path)),
    }
    path = hub_manifest_path(config_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def read_hub_manifest(config_dir: str | Path) -> dict[str, str] | None:
    """The hub manifest, or None when no hub is set up in ``config_dir``.

    Only a well-formed ``dev-org.hub-manifest.v1`` document is accepted; a
    different file under the same name is treated as "no hub" so a broken or
    foreign manifest never sends the reader to a guessed place.
    """
    path = hub_manifest_path(config_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not isinstance(data, dict) or data.get("schema") != HUB_MANIFEST_SCHEMA:
        return None
    return {key: str(data[key]) for key in ("project", "log", "replica") if key in data}


__all__ = [
    "HUB_MANIFEST_FILENAME",
    "HUB_MANIFEST_SCHEMA",
    "REPLICA_DIRNAME",
    "REPLICA_FILENAME",
    "LogReplica",
    "ReplicaCopyError",
    "hub_manifest_path",
    "read_hub_manifest",
    "replica_dir",
    "replica_path",
    "write_hub_manifest",
]
