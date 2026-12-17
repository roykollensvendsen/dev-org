"""Retry a fetch into the shared clone that lost a ref-lock race (issue #1110).

Every delivery fetches into one shared copy of the repository. When two
fetches run at the same moment, git refuses one of them because it cannot
lock a ref the other is moving. The race is harmless: a second fetch a moment
later succeeds. So a fetch that fails with one of those messages is tried
again, up to ``RETRIES`` more times after a short random pause, and each
retry is written to the trace as ``delivery.fetch_retried`` naming the ref.
Any other failure is raised at once, exactly as before.
"""

from __future__ import annotations

import random
import re
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: How many times a fetch that lost a ref-lock race is tried again.
RETRIES = 3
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
    """Run ``run`` (one fetch); retry it while it fails with a ref-lock race.

    ``emit`` receives one ``delivery.fetch_retried`` record per retry. The
    last failure, or any failure that is not a lock race, is raised as is.
    """
    for retry in range(1, RETRIES + 1):
        try:
            return run()
        except Exception as error:
            if not is_lock_race(str(error)):
                raise
            emit(_retried(retry, str(error)))
            sleep(pause())
    return run()


def git_fetch(git: Callable[..., str], emit: Callable[[dict[str, object]], None], *args: str) -> str:
    """Run ``git fetch <args>`` through ``git``, retrying a lost ref-lock race."""
    return fetch(lambda: git("fetch", *args), emit)


def _retried(retry: int, message: str) -> dict[str, object]:
    """The trace record for one retry of a fetch that lost a ref-lock race."""
    return {
        "event_type": "delivery.fetch_retried",
        "source": "dev-org",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"ref": ref_named(message), "retry": retry, "of": RETRIES, "reason": failure_detail(message)},
    }
