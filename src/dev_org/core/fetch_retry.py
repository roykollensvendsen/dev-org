"""Retry a fetch into the shared clone that lost a ref-lock race (issue #1110).

Every delivery fetches into one shared copy of the repository. When two
fetches run at the same moment, git refuses one of them because it cannot
lock a ref the other is moving. The race is harmless: a second fetch a moment
later succeeds. So a fetch that fails with one of those messages is tried
again, up to ``RETRIES`` more times after a short random pause, and each
retry is written to the trace as ``delivery.fetch_retried`` naming the ref.

Issue #1307 found races whose message did not reach the retry check. So each
fetch into the shared clone now holds a file lock in its ``.git`` folder, and
any other failure is tried once more after the same short pause before it is
raised.
"""

from __future__ import annotations

import contextlib
import fcntl
import random
import re
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Iterator

#: How many times a fetch that lost a ref-lock race is tried again.
RETRIES = 3
#: How many times a fetch that failed for any other reason is tried again.
OTHER_RETRIES = 1
#: The lock file, in the shared clone's ``.git`` folder, that one fetch holds at a time.
LOCK_NAME = "dev-org-fetch.lock"
#: The shortest and longest random pause before a retry, in seconds.
PAUSE_S = (0.5, 2.0)
#: The words git uses when a fetch loses a race for a ref's lock.
RACE_MARKERS = ("unable to update local ref", "cannot lock ref", "but expected")
#: The words that mark the lines of git's stderr that carry the real error.
ERROR_WORDS = ("error", "fatal", "rejected")
#: The ref git names in a quoted form inside its refusal.
_REF = re.compile(r"'(refs/[^']+)'")


def failure_detail(stderr: str, limit: int = 400) -> str:
    """The lines of git's stderr that say what went wrong (issue #1307).

    git writes progress and the list of new tags to stderr too, so its tail
    can hide the real error. The lines holding ``error``, ``fatal`` or
    ``rejected`` are kept; when none do, the tail is kept as before.
    """
    lines = [line.strip() for line in stderr.splitlines()]
    errors = [line for line in lines if any(word in line.lower() for word in ERROR_WORDS)]
    detail = "\n".join(errors) if errors else stderr.strip()
    return detail[-limit:]


def is_lock_race(message: str) -> bool:
    """Whether a fetch's failure reads as a lost ref-lock race."""
    lowered = message.lower()
    return any(marker in lowered for marker in RACE_MARKERS)


def ref_named(message: str) -> str:
    """The ref a ref-lock refusal names, or ``"unknown"`` when it names none."""
    found = _REF.search(message)
    return found.group(1) if found else "unknown"


def fetch(
    run: Callable[[], str],
    emit: Callable[[dict[str, object]], None],
    *,
    sleep: Callable[[float], None] = time.sleep,
    pause: Callable[[], float] = lambda: random.SystemRandom().uniform(*PAUSE_S),
) -> str:
    """Run ``run`` (one fetch); retry a ref-lock race, and once any other failure.

    ``emit`` receives one ``delivery.fetch_retried`` record per retry. A lock
    race is tried again up to ``RETRIES`` times, any other failure up to
    ``OTHER_RETRIES`` times; the failure after that is raised as is.
    """
    races = others = 0
    while True:
        try:
            return run()
        except Exception as error:
            message = str(error)
            race = is_lock_race(message)
            if race and races < RETRIES:
                races += 1
                emit(_retried(races, RETRIES, message))
            elif not race and others < OTHER_RETRIES:
                others += 1
                emit(_retried(others, OTHER_RETRIES, message))
            else:
                raise
            sleep(pause())


def git_fetch(
    git: Callable[..., str],
    emit: Callable[[dict[str, object]], None],
    *args: str,
    lock: pathlib.Path | None = None,
) -> str:
    """Run ``git fetch <args>`` through ``git``, one fetch at a time, with retries.

    ``lock`` is the shared clone; each try holds its fetch lock, so two lanes
    never fetch into it at once. Without it the fetch runs unlocked.
    """

    def once() -> str:
        with fetch_lock(lock):
            return git("fetch", *args)

    return fetch(once, emit)


@contextlib.contextmanager
def fetch_lock(repo: pathlib.Path | None) -> Iterator[None]:
    """Hold the shared clone's fetch lock; a no-op when ``repo`` has no ``.git`` folder."""
    git_dir = repo / ".git" if repo is not None else None
    if git_dir is None or not git_dir.is_dir():
        yield
        return
    with (git_dir / LOCK_NAME).open("a") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _retried(retry: int, of: int, message: str) -> dict[str, object]:
    """The trace record for one retry of a failed fetch."""
    return {
        "event_type": "delivery.fetch_retried",
        "source": "dev-org",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"ref": ref_named(message), "retry": retry, "of": of, "reason": failure_detail(message)},
    }
