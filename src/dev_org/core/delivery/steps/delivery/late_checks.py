"""Local checks a late delivery leaves to CI, recorded as skipped (issue #3265).

A delivery past two thirds of its budget (20 of 30 minutes) starts no further
general local check: the time left goes to opening its pull request, and CI
runs what was left out. A check left out is written down as skipped, never
as passed, so no reader of ``passed`` mistakes it for green. The issue's own
try command is not a general check: it always runs. Nor is the project's lint
gate, which takes seconds and saves a whole attempt: a late delivery still runs
it on the head it pushes (issue #5147).

When every general check was skipped, the run says the head was not checked
locally, and an earlier run's JUnit file is not read as its result (issue #5121).
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from dev_org.model.results.junit_results import HEAD_NOT_CHECKED

if TYPE_CHECKING:
    from collections.abc import Mapping
#: The share of the delivery's budget after which no general local check starts.
LATE_SHARE = 2 / 3

#: The key that marks a check result as not run because the delivery was late.
SKIPPED = "skipped"

#: The mark on the lint gate a late delivery still ran on its head (issue #5147).
LATE_LINT_MARK: dict[str, object] = {"late_lint": True}


def late_at(started: float, budget_s: int, *, cut_short_at: float | None = None, reserve_s: int = 0) -> float:
    """The monotonic time after which a delivery that started at ``started`` is late.

    An attempt cut short at its engine deadline ends past two thirds of the
    budget, so the checks it must run (DEL-R12) were always skipped. It keeps
    the checks' reserved ``reserve_s`` from ``cut_short_at``, when the engine stopped (issue #5910).
    """
    late = started + budget_s * LATE_SHARE
    if cut_short_at is None:
        return late
    return max(late, cut_short_at + reserve_s)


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


def first_run(items: list[dict[str, object]]) -> dict[str, object]:
    """The first check that ran, whose output the body shows; the first check when none ran.

    A late delivery skips its general checks but still runs its lint gate, and
    the draft's body must show the lint lines, not a skipped check's note (issue #5147).
    """
    return next((item for item in items if not is_skipped(item)), items[0])


def skipped_line(item: dict[str, object], verified_head: str) -> str:
    """The pull request's line for a check that was skipped, saying CI decides."""
    command = str(item.get("command") or "")
    return (
        f"- Local checks at {verified_head[:7]}: `{command}`: skipped, not run "
        "because the delivery was late; CI's run decides."
    )


def none_ran(general: list[dict[str, object]]) -> bool:
    """True when there were general checks and the late delivery skipped every one (issue #5121)."""
    return bool(general) and all(is_skipped(item) for item in general)


def unchecked_lines(verification: Mapping[str, object], verified_head: str) -> list[str]:
    """The pull request's line for a head no general local check ran on, or nothing."""
    if not verification.get(HEAD_NOT_CHECKED):
        return []
    line = (
        f"- The pushed head {verified_head[:7]} was not checked locally: the delivery was late, "
        "so no local check ran on it, and no earlier run's result stands for it; CI's run decides."
    )
    return [line]


def time_left(budget_s: float, ends_at: float | None) -> float:
    """The check budget, cut to the delivery's time left; at least one second."""
    if ends_at is None:
        return budget_s
    return max(1.0, min(budget_s, ends_at - time.monotonic()))
