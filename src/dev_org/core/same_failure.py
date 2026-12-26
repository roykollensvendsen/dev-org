"""Remember which tests an issue's released red drafts failed (issue #1560).

On 18 December issue #1512 was picked eight times in four hours, and every
draft went red on the same documented-command test. The loop forgot each
failure when it released the draft, so it could not see the repetition.

:class:`FailureMemory` keeps, per issue, how many released red drafts
failed each test. :func:`remembering` wraps the board's fetch: an issue
with earlier failures gets a lead in its body that names the tests and the
counts, so the next attempt's prompt opens with them; an issue whose same
test failed :data:`HOLD_AFTER` times is held with ``needs:split`` and a
comment instead of being picked again. The hold itself is a callable the
caller wires over its gateway (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from dev_org.core.labels import NEEDS_SPLIT_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from dev_org.core.board import BoardIssue

#: How many released red drafts on the same test hold the issue.
HOLD_AFTER = 3

#: The heading the earlier failures are put under, at the top of the issue body.
FAILED_BEFORE_HEADING = "## Tests that failed before"

#: The event written when an issue is held for a repeated failure.
HELD_EVENT = "ci.same_failure_held"


@dataclass
class FailureMemory:
    """Per issue, the failing tests of each released red draft, in order."""

    released: dict[str, list[tuple[str, tuple[str, ...]]]] = field(default_factory=dict)
    held: set[str] = field(default_factory=set)

    def record(self, issue: str, pr: str, tests: Iterable[str]) -> None:
        """Note one released red draft of ``issue`` and the tests it failed."""
        self.released.setdefault(_number(issue), []).append((pr, tuple(tests)))

    def counts(self, issue: str) -> dict[str, int]:
        """How many released drafts of ``issue`` failed each test, most often first."""
        tally: dict[str, int] = {}
        for _, tests in self.released.get(_number(issue), []):
            for test in tests:
                tally[test] = tally.get(test, 0) + 1
        return dict(sorted(tally.items(), key=lambda item: -item[1]))

    def repeated(self, issue: str) -> tuple[str, ...]:
        """The tests that failed in at least :data:`HOLD_AFTER` released drafts."""
        return tuple(test for test, times in self.counts(issue).items() if times >= HOLD_AFTER)

    def prs(self, issue: str, test: str) -> tuple[str, ...]:
        """The pull requests whose released draft failed ``test``."""
        return tuple(pr for pr, tests in self.released.get(_number(issue), []) if test in tests)


#: The loop's one memory, shared by the red-CI step that records and the fetch that reads.
MEMORY = FailureMemory()


def failed_before_lead(counts: dict[str, int]) -> str:
    """The section the next attempt's prompt opens with, or ``""`` with no earlier failure."""
    if not counts:
        return ""
    lines = [
        FAILED_BEFORE_HEADING,
        "",
        "Earlier attempts at this issue were released red on these tests. Fix their cause first:",
        "",
    ]
    lines += [f"- `{test}`: failed in {_times(times)}" for test, times in counts.items()]
    return "\n".join(lines) + "\n"


def hold_comment(memory: FailureMemory, issue: str, tests: Iterable[str]) -> str:
    """The comment that holds the issue, naming each repeated test and its attempts."""
    lines = ["The same test failed in several attempts at this issue, so it is held for a split:", ""]
    for test in tests:
        prs = ", ".join(f"PR #{pr}" for pr in memory.prs(issue, test))
        lines.append(f"- `{test}` failed in {_times(len(memory.prs(issue, test)))}: {prs}")
    lines += ["", f"Name what the test needs in the issue, or split it, then take off `{NEEDS_SPLIT_LABEL}`."]
    return "\n".join(lines)


def remembering(
    fetch: Callable[[], list[BoardIssue]],
    memory: FailureMemory,
    hold: Callable[[str, str], None],
    emit: Callable[[str, dict[str, object]], None] | None = None,
) -> Callable[[], list[BoardIssue]]:
    """The board, with each issue's earlier failures in its body and repeat offenders held.

    ``hold(issue, comment)`` labels the issue ``needs:split`` and writes the
    comment; it runs once per issue. A held issue carries the label in the
    returned board at once, so the selector skips it in the same look.
    """

    def _fetch() -> list[BoardIssue]:
        return [_remember(issue) for issue in fetch()]

    def _remember(issue: BoardIssue) -> BoardIssue:
        number = _number(issue.external_id)
        repeated = memory.repeated(number)
        if repeated:
            if number not in memory.held:
                hold(number, hold_comment(memory, number, repeated))
                memory.held.add(number)
                if emit is not None:
                    emit(HELD_EVENT, {"issue": number, "tests": list(repeated)})
            return replace(issue, labels=issue.labels | {NEEDS_SPLIT_LABEL})
        lead = failed_before_lead(memory.counts(number))
        return replace(issue, body=f"{lead}\n{issue.body}") if lead else issue

    return _fetch


def local_checks_failure(error: Exception) -> tuple[str, frozenset[str]] | None:
    """The failing check and tests a local-checks failure names, or None (DEL-R63).

    Like :func:`failure_reason`, the loop reads which check failed and which
    tests failed off the exception itself — its ``failed_check`` and
    ``failed_tests`` attributes — so it stays unaware of which concrete
    delivery raised it (ADR-DEV-012). Returns None when the failure names no
    check or no test, so such a failure never drives the checks-broken pause.
    The pair is the ``same way`` a failure failed: two issues failing the same
    check and the same set of tests fail alike (DEL-R64).
    """
    check = getattr(error, "failed_check", None)
    tests = getattr(error, "failed_tests", None)
    if not (isinstance(check, str) and check):
        return None
    if not isinstance(tests, (list, tuple, set, frozenset)):
        return None
    names = frozenset(str(test) for test in tests)
    return (check, names) if names else None


def _number(issue: str) -> str:
    return str(issue).removeprefix("GH-")


def _times(count: int) -> str:
    return "1 attempt" if count == 1 else f"{count} attempts"
