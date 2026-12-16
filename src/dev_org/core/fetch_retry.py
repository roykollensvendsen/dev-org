"""Retry a fetch into the shared clone that lost a ref-lock race (issue #1110).

Every delivery fetches into one shared copy of the repository. When two
fetches run at the same moment, git refuses one of them because it cannot
lock a ref the other is moving. The race is harmless: a second fetch a
moment later succeeds. So a fetch failing with one of those messages is
tried again, up to three times after a short random pause, and each retry
is written to the trace as ``delivery.fetch_retried`` naming the ref. Any
other failure is raised at once, exactly as before.
"""

from __future__ import annotations

import re
import secrets
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: Words git uses when a fetch loses the lock on a ref to another fetch.
RACE_MARKERS = ("unable to update local ref", "cannot lock ref", "but expected")
#: How many times a lost race is tried again before the failure stands.
MAX_RETRIES = 3
#: The longest random pause, in seconds, before a retry.
MAX_PAUSE_S = 2.0
FETCH_RETRIED_EVENT = "delivery.fetch_retried"

_REF = re.compile(r"(?:ref|for ref) '([^']+)'")


def is_ref_lock_race(message: str) -> bool:
    """True when a failed fetch's message says it lost a ref-lock race."""
    lowered = message.lower()
    return any(marker in lowered for marker in RACE_MARKERS)


def raced_ref(message: str, args: tuple[str, ...]) -> str:
    """The ref git names in the failure, or the fetch's own arguments."""
    found = _REF.search(message)
    if found:
        return found.group(1)
    return " ".join(args)


def fetch(
    git: Callable[..., str],
    *args: str,
    emit: Callable[[dict[str, object]], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    pause: Callable[[], float] = lambda: secrets.SystemRandom().uniform(0.2, MAX_PAUSE_S),
) -> str:
    """Run ``git fetch *args``, retrying only a lost ref-lock race.

    ``git`` is the caller's git runner, which raises on a non-zero exit with
    git's message in the error. A race is retried up to ``MAX_RETRIES``
    times; the last race, or any other failure, is raised unchanged.
    """
    attempt = 0
    while True:
        try:
            return git("fetch", *args)
        except Exception as error:
            message = str(error)
            if attempt >= MAX_RETRIES or not is_ref_lock_race(message):
                raise
            attempt += 1
            if emit is not None:
                emit(
                    {
                        "event_type": FETCH_RETRIED_EVENT,
                        "source": "dev-org",
                        "ref": raced_ref(message, args),
                        "retry": attempt,
                        "reason": message[-200:],
                    }
                )
            sleep(pause())
