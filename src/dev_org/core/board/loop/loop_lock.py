"""The one loop lock: which loop runs, and who may start (GEN-R36, DEL-R28).

There is one loop lock, ``~/.local/state/dev-org/loop.lock``, moved by
``XDG_STATE_HOME`` like everything else of DEL-R28, and it names the version:
the lock file holds the process id, the process's start marker and the program
version that started the loop. The plain ``dev-org`` of every generation uses
the same two folders, so a start of any generation finds another's lock and a
candidate under test, whose ``XDG_STATE_HOME`` points at a temporary folder,
never collides with the parent's lock (GEN-R36).

A lock whose process is gone, or whose start marker differs, is stale and is
replaced (DEL-R28). ``dev-org start`` refuses while the lock names a *live*
loop of another generation, or an attempt of that generation still runs: it
names that generation and exits with code 1, as refusals do (GEN-E8). Ending a
loop — the ``dev-org stop`` of GEN-R35 and GEN-R37 — writes the shared
``loop-stop`` marker in the state folder, and only when the lock's record
proves dev-org started the process it names (DEL-R36), so a reused process id
is never signalled.

The module knows only files, processes and versions — never an adapter or an
engine (ADR-DEV-012). The caller (the start command) supplies the version it
runs as and, for the "an attempt still runs" clause, a hook that says whether
a delivery of the locked generation is in flight.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.board.loop import stop_request
from dev_org.foundation.state import forms
from dev_org.foundation.state.generations import generation_of_version

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

#: The schema the lock file carries, so a reader can tell the shape it reads.
LOCK_SCHEMA = "dev-org.loop-lock.v1"

#: The file name under the state folder (DEL-R28); the folder is moved by
#: XDG_STATE_HOME, the file name is the one form every generation shares.
LOCK_FILE = "loop.lock"


@dataclass(frozen=True)
class LoopLock:
    """What the one loop lock names: the loop that runs, and the version that started it."""

    version: str
    pid: int
    started_at: datetime
    #: The process's start marker in clock ticks since boot, when readable
    #: (/proc/<pid>/stat field 22). A lock whose start marker differs from the
    #: process that now holds the pid is stale (DEL-R28): the pid was reused.
    start_ticks: int | None = None

    @property
    def generation(self) -> int:
        """The generation the version belongs to (GEN-R13)."""
        return _generation(self.version)


@dataclass(frozen=True)
class Refusal:
    """Why a start may not run, and the generation that stands in its way."""

    generation: int
    #: What still runs: a delivery line, or the two-loops rule alone.
    running: str | None = None


def lock_path(root: Path | None = None) -> Path:
    """The one lock file, under the state folder the caller names (DEL-R28)."""
    return forms.loop_lock_path(root)


def _generation(version: str) -> int:
    """A version's generation; an unparseable version belongs to generation 1.

    A development checkout has no recorded version (``program_version`` reads
    ``unknown``) and is generation 1, like every version below ``1.0.0``
    (GEN-R13).
    """
    try:
        return generation_of_version(version)
    except ValueError:
        return 1


def _pid_exists(pid: int) -> bool:
    """Whether a process with this id is alive, without signalling it."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # the process exists; only another user may signal it
    except OSError:
        return False
    return True


def _start_ticks(pid: int) -> int | None:
    """A process's start marker in ticks since boot (/proc/<pid>/stat field 22).

    ``None`` when the marker cannot be read (a foreign system, a process that
    is gone, or a pid that does not exist): liveness then falls back to the
    process's existence alone.
    """
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        # The comm field may contain spaces and parentheses, so split after the
        # last ')': fields 3..22 then start at index 0 (state), and starttime is
        # the 20th of them (field 22 of the whole line, 1-based).
        rest = stat[stat.rindex(")") + 2 :].split()
        return int(rest[19])
    except ValueError, IndexError:
        return None


#: The start marker, public for the picking lease that reuses it (t-GH-1200).
start_ticks = _start_ticks


def read(root: Path | None = None) -> LoopLock | None:
    """The lock as it stands, or None when there is no lock or it cannot be read.

    A lock that cannot be read is treated as absent: the file is dev-org's own,
    and an unreadable one will be replaced on the next write.
    """
    path = lock_path(root)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not isinstance(raw, dict) or raw.get("schema") != LOCK_SCHEMA:
        return None
    try:
        pid = int(raw["pid"])
        started_at = datetime.fromisoformat(raw["started_at"])
    except KeyError, TypeError, ValueError:
        return None
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=UTC)
    start_ticks = raw.get("start_ticks")
    return LoopLock(
        version=str(raw.get("version", "")),
        pid=pid,
        started_at=started_at,
        start_ticks=int(start_ticks) if start_ticks is not None else None,
    )


def write(
    version: str,
    *,
    root: Path | None = None,
    pid: int | None = None,
    started_at: datetime | None = None,
) -> LoopLock:
    """Write the one loop lock, naming this loop and the version that started it.

    The write is atomic (a temp file renamed over the lock), so a reader never
    sees half a lock. ``pid`` defaults to this process, ``started_at`` to now.
    """
    lock = LoopLock(
        version=version,
        pid=pid if pid is not None else os.getpid(),
        started_at=started_at if started_at is not None else datetime.now(UTC),
        start_ticks=_start_ticks(pid if pid is not None else os.getpid()),
    )
    path = lock_path(root)
    payload = {
        "schema": LOCK_SCHEMA,
        "version": lock.version,
        "pid": lock.pid,
        "started_at": lock.started_at.isoformat(),
        "start_ticks": lock.start_ticks,
    }
    tmp = path.with_name(path.name + ".tmp")
    with _changing(path):
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
    return lock


@contextlib.contextmanager
def _changing(path: Path) -> Iterator[None]:
    """Let one process at a time change the lock, so a clear never removes a lock just taken over."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(f"{path.name}.guard").open("a", encoding="utf-8") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        yield


def clear(root: Path | None = None) -> None:
    """Remove the lock if it names this process, best-effort.

    After a restart the old loop ends while the lock already names the new
    one; that lock stays (GEN-R36). A failed removal never fails the loop.
    """
    path = lock_path(root)
    own = os.getpid()
    with contextlib.suppress(OSError), _changing(path):
        lock = read(root)
        if lock is not None and (lock.pid, lock.start_ticks) == (own, _start_ticks(own)):
            path.unlink()


def is_live(
    lock: LoopLock,
    *,
    pid_exists: Callable[[int], bool] = _pid_exists,
    start_ticks: Callable[[int], int | None] = _start_ticks,
) -> bool:
    """Whether the loop the lock names is live now (DEL-R28).

    Live means the process exists and its start marker matches the lock's. A
    lock whose process is gone, or whose start marker differs, is stale and is
    replaced. When no start marker is readable, existence decides.
    """
    if not pid_exists(lock.pid):
        return False
    if lock.start_ticks is None:
        return True
    now = start_ticks(lock.pid)
    if now is None:
        return True  # the marker is not readable now; existence decides
    return now == lock.start_ticks


def is_stale(
    lock: LoopLock,
    *,
    pid_exists: Callable[[int], bool] = _pid_exists,
    start_ticks: Callable[[int], int | None] = _start_ticks,
) -> bool:
    """The opposite of :func:`is_live`: the lock may be replaced (DEL-R28)."""
    return not is_live(lock, pid_exists=pid_exists, start_ticks=start_ticks)


def refuse(
    own_version: str,
    *,
    root: Path | None = None,
    pid_exists: Callable[[int], bool] = _pid_exists,
    start_ticks: Callable[[int], int | None] = _start_ticks,
    attempts_running: Callable[[], str | None] | None = None,
) -> Refusal | None:
    """The GEN-R36 refusal for a start, or None when a start may go on.

    ``dev-org start`` refuses while the lock names a *live* loop of another
    generation, or an attempt of that generation still runs. It names that
    generation. A lock of the caller's own generation is not a refusal here:
    a second start inside one generation is DEL-R9's business. ``running``, the
    caller's hook, returns a line describing the delivery still in flight, or
    None; the refusal carries it when the caller knows it (GEN-E8's why line).
    """
    lock = read(root)
    if lock is None:
        return None
    own = _generation(own_version)
    if lock.generation == own:
        return None
    if is_live(lock, pid_exists=pid_exists, start_ticks=start_ticks):
        running = attempts_running() if attempts_running is not None else None
        return Refusal(generation=lock.generation, running=running)
    if attempts_running is not None:
        running = attempts_running()
        if running is not None:
            # The loop's own process is gone, but a delivery of its generation
            # still runs: a new generation must not take the board over it.
            return Refusal(generation=lock.generation, running=running)
    return None


def stop(
    root: Path | None = None,
    *,
    lock: LoopLock | None = None,
    pid_exists: Callable[[int], bool] = _pid_exists,
    start_ticks: Callable[[int], int | None] = _start_ticks,
) -> bool:
    """Ask the loop the lock names to stop, when the record proves dev-org started it.

    ``dev-org stop`` of GEN-R35 and GEN-R37 ends the loop by writing the shared
    ``loop-stop`` marker in the state folder (DEL-R28), which the loop obeys at
    its next boundary. The lock is the record of ownership (DEL-R36): a stop
    is written only when the lock names a live loop — never for a stale lock or
    a reused process id. Returns whether a stop request was written.
    """
    locked = lock if lock is not None else read(root)
    if locked is None:
        return False
    if is_stale(locked, pid_exists=pid_exists, start_ticks=start_ticks):
        return False
    marker = forms.loop_stop_path(root)
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        # The request names who asked (DEL-R48), as every writer of the marker does.
        request = {
            **stop_request.request_record("dev-org stop"),
            "loop_started_at": locked.started_at.isoformat(),
        }
        marker.write_text(json.dumps(request) + "\n", encoding="utf-8")
    except OSError:
        return False
    return True


__all__ = [
    "LOCK_FILE",
    "LOCK_SCHEMA",
    "LoopLock",
    "Refusal",
    "clear",
    "is_live",
    "is_stale",
    "lock_path",
    "read",
    "refuse",
    "start_ticks",
    "stop",
    "write",
]
