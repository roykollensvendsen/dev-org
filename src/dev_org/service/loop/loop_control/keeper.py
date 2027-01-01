"""The keeper: start a lost loop again within 60 seconds (DEL-R16, DEL-R17).

A loop is lost when its lock names a process that is gone and nobody asked it
to stop. The keeper looks at the lock and the stop marker alone, every
``CHECK_EVERY_S`` seconds, and starts the loop when it is lost. It never
starts a loop that runs, one asked to stop, or one that ended cleanly and
removed its lock.

The started loop itself writes ``loop stopped`` with the old loop's last
event time, then ``loop started`` (the ``lost`` reader of its stop reasons),
so the keeper journals nothing of its own and no stop is written twice.
How to start the loop is the caller's choice: it hands ``start`` in.
"""

from __future__ import annotations

import subprocess
import sys
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.board.loop import loop_lock
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable

#: How often the keeper looks; twice a minute keeps a restart within 60 s.
CHECK_EVERY_S = 30.0

#: The longest a lost loop may wait for its start (DEL-R17).
RESTART_WITHIN_S = 60.0


def _stop_marker_present() -> bool:
    """Whether a stop request waits in the shared ``loop-stop`` marker."""
    return forms.loop_stop_path().exists()


@dataclass(frozen=True)
class KeeperParts:
    """What the keeper reads and does; a test replaces each part."""

    #: Starts ``dev-org work --loop``; the caller chooses how.
    start: Callable[[], object]
    read_lock: Callable[[], loop_lock.LoopLock | None] = loop_lock.read
    is_live: Callable[[loop_lock.LoopLock], bool] = loop_lock.is_live
    stop_requested: Callable[[], bool] = _stop_marker_present
    sleep: Callable[[float], None] = time.sleep


def is_lost(parts: KeeperParts) -> bool:
    """Whether the lock names a process that is gone while no stop is asked for."""
    if parts.stop_requested():
        return False
    lock = parts.read_lock()
    if lock is None:
        return False
    return not parts.is_live(lock)


def keep_once(parts: KeeperParts) -> bool:
    """Look once, and start the loop when it is lost; says whether it started one."""
    if not is_lost(parts):
        return False
    parts.start()
    return True


def start_loop_process() -> subprocess.Popen[bytes]:
    """Start ``dev-org work --loop`` detached, its output in the log folder.

    The new session outlives the keeper, so stopping the keeper never stops the loop.
    """
    log = forms.log_dir() / "keeper-loop.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("ab") as out:
        return subprocess.Popen(
            [sys.executable, "-m", "dev_org.cli", "work", "--loop"],
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )


def installed_parts() -> KeeperParts:
    """The parts ``dev-org keep`` runs with: the real lock, the real marker, a real start."""
    return KeeperParts(start=start_loop_process)


def keep(parts: KeeperParts, *, rounds: int | None = None, every_s: float = CHECK_EVERY_S) -> int:
    """Look every ``every_s`` seconds, ``rounds`` times or for ever; returns how many starts.

    After a start the keeper waits a whole round, so a loop still writing its
    new lock is never started twice.
    """
    started = 0
    done = 0
    while rounds is None or done < rounds:
        started += keep_once(parts)
        done += 1
        parts.sleep(every_s)
    return started


__all__ = [
    "CHECK_EVERY_S",
    "RESTART_WITHIN_S",
    "KeeperParts",
    "installed_parts",
    "is_lost",
    "keep",
    "keep_once",
    "start_loop_process",
]
