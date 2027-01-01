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

The module knows only files and processes, never an engine or an adapter
(ADR-DEV-012); the caller chooses the folder.
"""

from __future__ import annotations

import contextlib
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable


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
    path = _path(root, external_id)
    started = datetime.now(UTC).isoformat()
    mine = Claim(
        path=path,
        external_id=external_id,
        attempt_id=attempt_id,
        pid=os.getpid() if pid is None else pid,
        started_at=started,
    )
    record = {"external_id": external_id, "attempt_id": attempt_id, "pid": mine.pid, "started_at": started}
    for _ in range(3):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            holder = read(root, external_id)
            if holder is not None and holder.attempt_id == attempt_id:
                return holder
            if holder is not None and alive(holder.pid):
                raise ClaimRefusedError(holder) from None
            _release_dead(path, holder)
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(record, handle)
        return mine
    holder = read(root, external_id) or Claim(path, external_id, "unknown", 0, "unknown")
    raise ClaimRefusedError(holder)


def _release_dead(path: pathlib.Path, holder: Claim | None) -> None:
    """Remove a dead holder's (or a torn) claim, unless another attempt replaced it meanwhile."""
    if holder is not None:
        current = read(path.parent, holder.external_id)
        if current is not None and current.attempt_id != holder.attempt_id:
            return
    with contextlib.suppress(FileNotFoundError):
        path.unlink()


def release(claim: Claim) -> None:
    """Give up ``claim``; a claim another attempt now holds is left alone."""
    current = read(claim.path.parent, claim.external_id)
    if current is None or current.attempt_id != claim.attempt_id:
        return
    with contextlib.suppress(FileNotFoundError):
        claim.path.unlink()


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
