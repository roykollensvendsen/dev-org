"""Rerun a CI run that failed only because it could not reach GitHub (issue #1677).

On 18 December GitHub refused connections for a few minutes, and every run
started then failed in its checkout before any test ran. Such a run says
nothing about the change, yet the rerun-once rule of the CI hand-back (issue
#1383) did not fire, and main and four PRs stayed red until a hand rerun.

This module decides on such a run: :func:`unreachable` reads a failed job's
log, and :class:`UnreachableReruns` reruns it up to :data:`MAX_RERUNS` times,
:data:`SPACING` seconds apart, without a hand-back or an engine turn. After
that it answers ``stuck`` and the caller puts the run in Needs you.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Callable

#: How many times one head's unreachable run is rerun, and how far apart.
MAX_RERUNS = 3
SPACING = 300.0

#: The event of each such rerun, and of a run that still cannot reach GitHub.
UNREACHABLE_RERUN_EVENT = "ci.unreachable_rerun"
UNREACHABLE_EVENT = "ci.unreachable"

#: The words Needs you shows for a run whose reruns are spent.
NEEDS_YOU = "CI cannot reach GitHub"

_NETWORK = re.compile(
    r"Failed to connect to \S+ port \d+"
    r"|Could not (?:connect|resolve host)"
    r"|Connection (?:reset|refused|timed out)"
    r"|exit code 128"
    r"|The requested URL returned error: 5\d\d"
    r"|HTTP(?:/[\d.]+)? 5\d\d"
    r"|\b5\d\d (?:Internal Server Error|Bad Gateway|Service Unavailable|Gateway Time-?out)"
    r"|(?:Temporary failure|Name or service not known)",
    re.IGNORECASE,
)

#: Signs that the tests ran, so the failure is the change's, not the network's.
_TESTS_RAN = re.compile(r"(?:^|\s)(?:FAILED|ERROR) \S+::\S+|collected \d+ items?|=+ .*(?:passed|failed)")

Decision = Literal["rerun", "wait", "stuck"]


def unreachable(log: str) -> bool:
    """Whether a failed job's log stopped on a network error before any test ran."""
    return bool(_NETWORK.search(log)) and not _TESTS_RAN.search(log)


@dataclass
class UnreachableReruns:
    """How often each head's unreachable run was rerun, and when last."""

    clock: Callable[[], float] = time.monotonic
    _reruns: dict[tuple[str, str], list[float]] = field(default_factory=dict)

    def decide(self, pr: str, head_sha: str) -> Decision:
        """Rerun now, wait for the spacing, or give up as stuck."""
        done = self._reruns.get((pr, head_sha), [])
        if len(done) >= MAX_RERUNS:
            return "stuck"
        if done and self.clock() - done[-1] < SPACING:
            return "wait"
        return "rerun"

    def record(self, pr: str, head_sha: str) -> int:
        """Note a rerun of the head now; answer how many it has had."""
        done = self._reruns.setdefault((pr, head_sha), [])
        done.append(self.clock())
        return len(done)


def stuck_comment(check: str, pr: str) -> str:
    """The comment that puts a run whose reruns are spent in Needs you."""
    where = "main" if pr == "main" else f"PR #{pr}"
    return (
        f"{NEEDS_YOU}: the check {check} on {where} failed before its tests ran, "
        f"on a network error, {MAX_RERUNS} times in a row. Rerun it when GitHub answers again."
    )
