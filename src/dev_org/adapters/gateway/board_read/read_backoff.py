"""When the board may be read live again: once a loop cycle, and not during a rate limit's wait (issue #6873).

On 02.01 the loop read the live board about twice a second for twenty
seconds after an idle look, as its upkeep looked again and again, with
several GitHub calls each time, and tripped GitHub's short-term limit. The
loop now calls :func:`new_cycle` as each cycle begins, and every read in that
cycle gets the cycle's one live read. A process with no loop, such as a
status view, marks no cycle and reads live each time, as before.

A live read refused on a rate limit starts a wait of the time GitHub names,
or :data:`DEFAULT_WAIT_S`, in which no live read is made; ``board.read_backoff``
on the follow trace records the wait. A read refused in the wait fails like
any failed read, so the caller falls back to its kept copy.
"""

from __future__ import annotations

import math
import re
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.foundation.state import forms, trace_file
from dev_org.model.contracts.delivery_error import GITHUB_UNREACHABLE, DeliveryError

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.model.board.board import BoardIssue

#: The oldest a cycle's shared read may be before a read in a long cycle asks GitHub again.
MAX_SHARE_S = 300.0

#: The wait after a rate limit whose answer names no time.
DEFAULT_WAIT_S = 60.0

#: The longest wait any answer may set, so a misread number never stops the reads for good.
MAX_WAIT_S = 3600.0

_RETRY_AFTER = re.compile(r"retry[- ]after\D{0,5}(\d+)", re.IGNORECASE)
_RESET_AT = re.compile(r"x-ratelimit-reset\D{0,5}(\d{9,})", re.IGNORECASE)

#: The clock the pace is measured on; a test replaces it.
clock: Callable[[], float] = time.monotonic


@dataclass
class _Pace:
    """The last live read of one board, the cycle it was made in, and when the next may start."""

    read: list[BoardIssue] | None = None
    cycle: int = 0
    read_at: float = -math.inf
    runner: object = None
    wait_until: float = -math.inf


#: Each board's pace, and the loop's cycle count, by state folder, so a test's own folders start afresh.
_PACES: dict[tuple[str, str], _Pace] = {}
_CYCLES: dict[str, int] = {}

#: One live read at a time, so a reader that comes while one runs gets its answer.
_READING = threading.Lock()


def new_cycle() -> None:
    """Begin a loop cycle: the next board read asks GitHub, and the cycle's later reads share it."""
    folder = str(forms.state_dir())
    _CYCLES[folder] = _CYCLES.get(folder, 0) + 1


def paced(repo: str, run: object, live: Callable[[], list[BoardIssue]]) -> list[BoardIssue]:
    """The board's open issues: this cycle's live read, a fresh one, or the wait's refusal.

    ``run`` is the gh runner the read goes through; a read made through
    another runner is never shared. A refusal raises ``DeliveryError`` like a
    failed read.
    """
    folder = str(forms.state_dir())
    pace = _PACES.setdefault((folder, repo), _Pace())
    with _READING:
        cycle = _CYCLES.get(folder, 0)
        if _shares(pace, run, cycle):
            return _own_copy(pace.read or [])
        now = clock()
        if now < pace.wait_until:
            left = pace.wait_until - now
            message = f"dev-org work: cannot read the board: waiting {left:.0f} s after a rate limit"
            raise DeliveryError(message, reason=GITHUB_UNREACHABLE)
        try:
            read = live()
        except DeliveryError as error:
            _back_off_on_limit(pace, str(error), now)
            raise
        pace.read, pace.cycle, pace.read_at, pace.runner = read, cycle, clock(), run
        return _own_copy(read)


def _shares(pace: _Pace, run: object, cycle: int) -> bool:
    """Whether the kept read is this loop cycle's, through the same runner, and young enough to share."""
    if cycle == 0 or pace.read is None or pace.runner is not run:
        return False
    return pace.cycle == cycle and clock() - pace.read_at < MAX_SHARE_S


def _own_copy(read: list[BoardIssue]) -> list[BoardIssue]:
    """A list of its own for each reader, keeping the read's kind (a complete read stays complete)."""
    return type(read)(read)


def _back_off_on_limit(pace: _Pace, error: str, now: float) -> None:
    """Start the wait when the failed read was refused on a rate limit, and record it."""
    if "rate limit" not in error.lower():
        return
    wait = wait_named(error, time.time())
    pace.wait_until = now + wait
    _journal_backoff(wait, datetime.now(UTC) + timedelta(seconds=wait), error)


def wait_named(error: str, now_epoch: float) -> float:
    """The seconds GitHub's answer says to wait, or :data:`DEFAULT_WAIT_S` when it names none."""
    after = _RETRY_AFTER.search(error)
    reset = _RESET_AT.search(error)
    if after is not None:
        wait = float(after[1])
    elif reset is not None:
        wait = float(reset[1]) - now_epoch
    else:
        wait = DEFAULT_WAIT_S
    return min(max(wait, 1.0), MAX_WAIT_S)


def _journal_backoff(wait: float, until: datetime, error: str) -> None:
    """Write one ``board.read_backoff`` record to the follow trace, shaped like the loop's events."""
    payload = {"wait_s": round(wait, 1), "until": until.isoformat(), "error": error[-200:]}
    record: dict[str, object] = {
        "event_type": "board.read_backoff",
        "task_id": "",
        "title": "",
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": payload,
    }
    trace_file.append_record(forms.config_dir() / "follow.jsonl", record)


__all__ = ["DEFAULT_WAIT_S", "MAX_SHARE_S", "MAX_WAIT_S", "new_cycle", "paced", "wait_named"]
