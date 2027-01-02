"""Only one live attempt may hold an issue at a time (issue #1178).

On 16 December three attempts on issue #1176 ran at once: one started by
hand with ``dev-org deliver``, two picked by the loop. The loop skipped an
issue only when one of its own sessions held it, so it never saw the hand
started one, and the third attempt stashed and moved the folder the first
was writing in. That work survived only as a stash.

Now every attempt takes a claim on its issue before it touches any folder:
a small file naming the attempt, its process and its start time. The file
is created exclusively, so of two attempts racing for one issue exactly one
wins; the other is refused with the holder's attempt id and start time. A
claim whose process is gone (a crash, a kill) holds nothing: the next
attempt releases it and takes its own.

The claim asks no store (DEL-R8, issue #6837): while PostgreSQL is down the
lease in the operations journal lives only in one process, and this file on
the hub is what still keeps a second delivery out. Taking and releasing run
under a lock file beside the claim, so two processes never both decide that
a dead claim is theirs to replace.

The module knows only files and processes, never an engine or an adapter
(ADR-DEV-012); the caller chooses the folder.

Only the one scheduler takes a claim (RUN-R4, issue #6866):
``tests/test_one_scheduler_claims.py`` names every caller of :func:`take`
outside its short list. A new way to start a delivery asks the scheduler,
and is never added to that list.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Iterator


@dataclass(frozen=True)
class Claim:
    """Which attempt holds an issue: its id, its process and its start time."""

    path: pathlib.Path
    external_id: str
    attempt_id: str
    pid: int
    started_at: str


class ClaimRefusedError(RuntimeError):
    """A second attempt on an issue that a live attempt already holds."""

    def __init__(self, holder: Claim) -> None:
        """Name the holder's attempt id and start time in the message."""
        self.holder = holder
        message = (
            f"issue {holder.external_id} is already held by the live attempt "
            f"{holder.attempt_id} (process {holder.pid}), started at "
            f"{holder.started_at}; a second attempt is refused so it cannot "
            "touch that attempt's workspace"
        )
        super().__init__(message)


def pid_alive(pid: int) -> bool:
    """Whether a process with ``pid`` still runs on this machine."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # it exists, it is just another user's
    return True


def _path(root: pathlib.Path, external_id: str) -> pathlib.Path:
    """The claim file of one issue: its id made safe for a file name."""
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in external_id)
    return root / f"{safe}.json"


def read(root: pathlib.Path, external_id: str) -> Claim | None:
    """The claim recorded for ``external_id``, or None when there is none."""
    path = _path(root, external_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not isinstance(data, dict):
        return None
    return Claim(
        path=path,
        external_id=str(data.get("external_id") or external_id),
        attempt_id=str(data.get("attempt_id") or ""),
        pid=int(data.get("pid") or 0),
        started_at=str(data.get("started_at") or ""),
    )


def live_holder(
    root: pathlib.Path, external_id: str, *, alive: Callable[[int], bool] = pid_alive
) -> Claim | None:
    """The live attempt holding ``external_id``, or None when no live one does."""
    claim = read(root, external_id)
    if claim is None or not alive(claim.pid):
        return None
    return claim


def take(
    root: pathlib.Path,
    *,
    external_id: str,
    attempt_id: str,
    pid: int | None = None,
    alive: Callable[[int], bool] = pid_alive,
) -> Claim:
    """Claim ``external_id`` for ``attempt_id``, or raise :class:`ClaimRefusedError`.

    A claim left by a process that is gone is released first. A claim
    already held by this same attempt is returned as it is.
    """
    root.mkdir(parents=True, exist_ok=True)
    mine = Claim(
        path=_path(root, external_id),
        external_id=external_id,
        attempt_id=attempt_id,
        pid=os.getpid() if pid is None else pid,
        started_at=datetime.now(UTC).isoformat(),
    )
    with _issue_lock(mine.path):
        holder = read(root, external_id)
        if holder is not None and holder.attempt_id == attempt_id:
            return holder
        if holder is not None and alive(holder.pid):
            raise ClaimRefusedError(holder)
        _write_whole(mine)
    return mine


@contextlib.contextmanager
def _issue_lock(path: pathlib.Path) -> Iterator[None]:
    """Hold the issue's lock file, so of two takers one decides at a time (issue #6837).

    The lock is the kernel's, on a file beside the claim: no store is asked,
    and a process that dies lets it go at once.
    """
    with path.with_suffix(".lock").open("a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _write_whole(claim: Claim) -> None:
    """Put ``claim`` in place in one step, so a reader never sees half a claim.

    A claim left by a process that is gone (or one that never read) is
    replaced; the caller holds the issue's lock, so no live claim is lost.
    """
    record = {
        "external_id": claim.external_id,
        "attempt_id": claim.attempt_id,
        "pid": claim.pid,
        "started_at": claim.started_at,
    }
    draft = claim.path.with_name(f"{claim.path.name}.{os.getpid()}.draft")
    draft.write_text(json.dumps(record), encoding="utf-8")
    draft.replace(claim.path)


def release(claim: Claim) -> None:
    """Give up ``claim``; a claim another attempt now holds is left alone."""
    if not _names(claim):
        return
    with _issue_lock(claim.path):
        if _names(claim):
            claim.path.unlink(missing_ok=True)


def _names(claim: Claim) -> bool:
    """Whether the claim file on disk still names ``claim``'s attempt."""
    current = read(claim.path.parent, claim.external_id)
    return current is not None and current.attempt_id == claim.attempt_id


def release_stopped(root: pathlib.Path, external_id: str) -> str | None:
    """Give up the claim on an issue that a person ended with ``dev-org stop`` (DEL-R8).

    A stop ends the delivery's flight, so the next ``dev-org deliver`` may
    claim the issue at once. The stopped attempt's own release later leaves
    the new claim alone, as it names another attempt. Returns the attempt id
    whose claim was given up, or None when nothing held the issue.
    """
    held = read(root, external_id)
    if held is None:
        return None
    release(held)
    return held.attempt_id


def refuse_foreign(root: pathlib.Path, external_id: str, attempt_id: str) -> None:
    """Raise :class:`ClaimRefusedError` when a live attempt other than ``attempt_id`` holds the issue.

    The guard runs before a delivery stashes, moves or resets a folder, so
    a workspace a live claim holds is never touched by anyone else.
    """
    holder = live_holder(root, external_id)
    if holder is not None and holder.attempt_id != attempt_id:
        raise ClaimRefusedError(holder)


def _bare(external_id: str) -> str:
    """An issue's number as the board names it: ``GH-12`` becomes ``12``."""
    return external_id.removeprefix("GH-")


def outside_holders(
    root: pathlib.Path, *, own_pid: int | None = None, alive: Callable[[int], bool] = pid_alive
) -> dict[str, str]:
    """Each issue a live attempt of another process claims, by bare number, to its claim (BOARD-R48).

    A person's ``dev-org deliver`` takes the same claim a loop's delivery
    does. Claims of ``own_pid`` (the loop's own lanes) are left out; a claim
    whose process is gone holds nothing. A claim file that is there but
    cannot be read holds its issue until it reads, as an unreadable
    dependency does (issue #831, issue #6652).
    """
    found: dict[str, str] = {}
    for path in sorted(root.glob("*.json")) if root.is_dir() else ():
        claim = read(root, path.stem)
        if claim is None:
            found.update(_unreadable(path))
            continue
        if claim.pid == own_pid or not alive(claim.pid):
            continue
        named = f"the live claim of attempt {claim.attempt_id} (process {claim.pid})"
        found[_bare(claim.external_id)] = named
    return found


def _unreadable(path: pathlib.Path) -> dict[str, str]:
    """The issue a claim file names by its file name, when the file is still there but unreadable."""
    if not path.exists():
        return {}  # released between the listing and the read: it holds nothing
    return {_bare(path.stem): f"its claim {path.name} could not be read, so it waits until the claim reads"}


__all__ = [
    "Claim",
    "ClaimRefusedError",
    "live_holder",
    "outside_holders",
    "pid_alive",
    "read",
    "refuse_foreign",
    "release",
    "release_stopped",
    "take",
]
