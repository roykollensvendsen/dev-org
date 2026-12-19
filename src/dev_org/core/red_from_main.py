"""Update a pull request that is red only because the main it ran on was red (issue #1816).

On 19 December PR #1800 was rebased onto main e4fb6fe1, which was red, and
failed with the same 13 tests main failed. The red-PR sweep
(``core.red_pr_sweep``) still handed it back to issue #1789, and the PR sat
blocked for an hour until the supervisor updated it from the green main.

Before the sweep holds a red pull request for the hand-back, it asks this
step. An evidence callable (wired by the caller over its gateway,
ADR-DEV-012) answers the PR's failing tests, the main commit it ran on, and
the tests main failed on that commit. When every failing test also failed
there, the branch is brought up to date, which runs the checks again, and
``ci.red_from_main`` goes to the trace instead of a hand-back.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: The event written when a red pull request is updated instead of handed back.
RED_FROM_MAIN_EVENT = "ci.red_from_main"


@dataclass(frozen=True)
class RedEvidence:
    """What one red pull request failed, and what the main commit under it failed."""

    tests: tuple[str, ...]
    base_sha: str
    base_tests: tuple[str, ...]


def from_main(evidence: RedEvidence) -> bool:
    """Whether every test the pull request failed also failed on the main commit it ran on."""
    if not evidence.tests or not evidence.base_sha:
        return False
    return set(evidence.base_tests).issuperset(evidence.tests)


@dataclass
class RedFromMain:
    """The sweep's question before a hand-back: whether a red PR is main's, and was updated."""

    evidence: Callable[[str], RedEvidence | None]
    update: Callable[[str], bool]
    emit: Callable[[str, dict[str, object]], None]

    def __call__(self, issue: str, pr: str) -> bool:
        """Update the branch of a PR red only from main; answer whether it was updated."""
        found = self.evidence(pr)
        if found is None or not from_main(found):
            return False
        if not self.update(pr):  # a conflict is the PR's own to solve, so it is handed back
            return False
        names = ", ".join(found.tests)
        reason = f"every failing test also failed on main {found.base_sha[:12]}: {names}"
        payload: dict[str, object] = {"issue": issue, "pr": pr, "base_sha": found.base_sha}
        self.emit(RED_FROM_MAIN_EVENT, {**payload, "tests": list(found.tests), "reason": reason})
        return True


__all__ = ["RED_FROM_MAIN_EVENT", "RedEvidence", "RedFromMain", "from_main"]
