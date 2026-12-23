"""Local checks a late delivery leaves to CI, recorded as skipped (issue #3265).

A delivery past two thirds of its budget (20 of 30 minutes) starts no further
general local check: the time left goes to opening its pull request, and CI
runs what was left out. A check left out is written down as skipped, never
as passed, so no reader of ``passed`` mistakes it for green. The issue's own
try command is not a general check: it always runs.
"""

from __future__ import annotations

import time

#: The share of the delivery's budget after which no general local check starts.
LATE_SHARE = 2 / 3

#: The key that marks a check result as not run because the delivery was late.
SKIPPED = "skipped"


def late_at(started: float, budget_s: int) -> float:
    """The monotonic time after which a delivery that started at ``started`` is late."""
    return started + budget_s * LATE_SHARE


def is_late(deadline: float | None) -> bool:
    """True when a deadline is set and has passed."""
    return deadline is not None and time.monotonic() >= deadline


def skipped_result(command: str) -> dict[str, object]:
    """The record of a general check the late delivery did not run."""
    return {
        "command": command,
        "passed": False,
        SKIPPED: True,
        "tail": ["not run: the delivery was late, so CI runs this check"],
    }


def is_skipped(item: object) -> bool:
    """True when a check result is one the late delivery did not run."""
    return isinstance(item, dict) and bool(item.get(SKIPPED))


def skipped_line(item: dict[str, object], verified_head: str) -> str:
    """The pull request's line for a check that was skipped, saying CI decides."""
    command = str(item.get("command") or "")
    return (
        f"- Local checks at {verified_head[:7]}: `{command}`: skipped, not run "
        "because the delivery was late; CI's run decides."
    )


def time_left(budget_s: float, ends_at: float | None) -> float:
    """The check budget, cut to the delivery's time left; at least one second."""
    if ends_at is None:
        return budget_s
    return max(1.0, min(budget_s, ends_at - time.monotonic()))
