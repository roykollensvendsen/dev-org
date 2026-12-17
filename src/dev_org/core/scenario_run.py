"""A scenario run: reset, drive the loop until every case ends, report expected and actual (issue #1348).

The run knows only two contracts: ``ScenarioLoop`` (take one look, stop) and
``CaseWatch`` (what happened to one issue so far). The caller picks the
adapters: the scripted-engine loop of the command, or stand-ins in the tests.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Protocol

from dev_org.core.scenario import reset

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.scenario import Scenario, ScenarioBoard

#: The actual outcome a case has while it has not reached an end.
PENDING = "pending"

#: The actual outcome a case has when the time limit passed first.
TIMED_OUT = "timed-out"


@dataclass(frozen=True)
class CaseObservation:
    """What one issue went through, with the time of each step in seconds."""

    outcome: str = PENDING
    picked: float | None = None
    pr_opened: float | None = None
    ci_green: float | None = None
    merged: float | None = None


class ScenarioLoop(Protocol):
    """The loop a run drives: one look at the board at a time, then a stop."""

    def look(self) -> None:
        """Let the loop take one look at the board and act on it."""
        ...

    def stop(self) -> None:
        """Stop the loop."""
        ...


class CaseWatch(Protocol):
    """Where a run reads what happened to one issue."""

    def observe(self, number: str) -> CaseObservation:
        """The issue's outcome so far and the times of its steps."""
        ...


@dataclass(frozen=True)
class CaseRow:
    """One line of the report: expected, actual, and the time of each step."""

    key: str
    issue: str
    expected: str
    actual: str
    passed: bool
    pick_to_pr: float | None
    pr_to_green: float | None
    green_to_merge: float | None


def _span(start: float | None, end: float | None) -> float | None:
    """The seconds between two steps, or None when either is missing."""
    if start is None or end is None:
        return None
    return round(end - start, 3)


def _row(key: str, issue: str, expected: str, seen: CaseObservation) -> CaseRow:
    """The report row for one case."""
    return CaseRow(
        key=key,
        issue=issue,
        expected=expected,
        actual=seen.outcome,
        passed=seen.outcome == expected,
        pick_to_pr=_span(seen.picked, seen.pr_opened),
        pr_to_green=_span(seen.pr_opened, seen.ci_green),
        green_to_merge=_span(seen.ci_green, seen.merged),
    )


def deadline(limit: float, clock: Callable[[], float]) -> Callable[[], bool]:
    """A check that turns true once ``limit`` seconds of ``clock`` have passed from now."""
    start = clock()
    return lambda: clock() - start >= limit


def run(
    board: ScenarioBoard,
    scenario: Scenario,
    loop: ScenarioLoop,
    watch: CaseWatch,
    timed_out: Callable[[], bool],
) -> list[CaseRow]:
    """Reset, look until every case has ended or ``timed_out`` says so, stop the loop, report."""
    filed = reset(board, scenario).filed
    seen: dict[str, CaseObservation] = {}
    try:
        while True:
            seen = {key: watch.observe(number) for key, number in filed.items()}
            if all(obs.outcome != PENDING for obs in seen.values()) or timed_out():
                break
            loop.look()
    finally:
        loop.stop()
    rows = []
    for case in scenario.cases:
        obs = seen.get(case.key, CaseObservation())
        if obs.outcome == PENDING:
            obs = CaseObservation(TIMED_OUT, obs.picked, obs.pr_opened, obs.ci_green, obs.merged)
        rows.append(_row(case.key, filed[case.key], case.outcome, obs))
    return rows


def _seconds(value: float | None) -> str:
    """A span for the text report."""
    return "-" if value is None else f"{value:g}s"


def report_text(rows: list[CaseRow]) -> list[str]:
    """The report as lines: one per case, then the count of passes."""
    lines = []
    for row in rows:
        verdict = "pass" if row.passed else "FAIL"
        lines.append(
            f"{verdict} #{row.issue} {row.key}: expected {row.expected}, actual {row.actual}"
            f" | pick->PR {_seconds(row.pick_to_pr)}, PR->green {_seconds(row.pr_to_green)},"
            f" green->merge {_seconds(row.green_to_merge)}"
        )
    passed = sum(row.passed for row in rows)
    lines.append(f"{passed} of {len(rows)} cases passed")
    return lines


def report_json(rows: list[CaseRow]) -> dict[str, object]:
    """The report as a JSON-ready object."""
    return {
        "cases": [asdict(row) for row in rows],
        "passed": sum(row.passed for row in rows),
        "total": len(rows),
    }
