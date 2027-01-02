"""Leave out a red run on main whose failing tests pass in a later finished run (issue #6955).

On 2 January main's last finished run was red from a test already fixed, and
the watch filed a second repair issue for it. A red run whose failing tests
all pass in a later run that finished, green or red for other tests, no longer
says anything about main, so the watch judges main without it and says which
run it left out and why.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.model.results.main_runs import MainRun


@dataclasses.dataclass(frozen=True)
class Superseded:
    """A red run left out, and the later finished run its failing tests passed in."""

    run: MainRun
    passed_in: MainRun


def _passes_in(run: MainRun, later: MainRun) -> bool:
    """Whether a later finished run shows every failing test of ``run`` passing."""
    if not later.verdict:
        return False
    if later.green:
        return True
    return bool(later.failing_tests) and not set(run.failing_tests) & set(later.failing_tests)


def _later_pass(run: MainRun, later: Sequence[MainRun]) -> MainRun | None:
    """The first later run its failing tests pass in, or None; a run naming no test never passes."""
    if not run.failing_tests:
        return None
    return next((after for after in later if _passes_in(run, after)), None)


def superseded(red: Sequence[MainRun]) -> list[Superseded]:
    """The red runs, oldest first, whose failing tests all pass in a later run of ``red``."""
    found: list[Superseded] = []
    for index, run in enumerate(red):
        passed_in = _later_pass(run, red[index + 1 :])
        if passed_in is not None:
            found.append(Superseded(run, passed_in))
    return found


def record(left_out: Sequence[Superseded]) -> list[dict[str, object]]:
    """The watch's record of each run left out: its commit, its tests, and where they passed."""
    return [
        {
            "sha": item.run.sha,
            "failing_tests": list(item.run.failing_tests),
            "passed_in": item.passed_in.sha,
            "why": "its failing tests pass in a later finished run on main",
        }
        for item in left_out
    ]
