"""A scenario run: reset, drive the loop until every case ends, report expected and actual (issue #1348).

The run knows only two contracts: ``ScenarioLoop`` (take one look, stop) and
``CaseWatch`` (what happened to one issue so far). The caller picks the
adapters: the scripted-engine loop of the command, or stand-ins in the tests.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Protocol

from dev_org.core.adapter_contracts.scenario import PENDING, CaseObservation, CaseWatch
from dev_org.core.comments import FAULT_WORDS, SPLIT, STOPPED, comment_kind, newest_not_a_slice_codes
from dev_org.core.scenario import reset

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.scenario import Scenario, ScenarioBoard, ScenarioCase

__all__ = [
    "PENDING",
    "TIMED_OUT",
    "CaseObservation",
    "CaseRow",
    "CaseWatch",
    "ScenarioLoop",
    "deadline",
    "report_json",
    "report_text",
    "run",
]

#: The actual outcome a case has when the time limit passed first.
TIMED_OUT = "timed-out"

#: The actual reason of a refused case whose issue carries no note naming a fault.
NO_REASON = "no reason named"


class ScenarioLoop(Protocol):
    """The loop a run drives: one look at the board at a time, then a stop."""

    def look(self) -> None:
        """Let the loop take one look at the board and act on it."""
        ...

    def stop(self) -> None:
        """Stop the loop."""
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
    #: The fault a refused case should name, and the one it named; empty for any other outcome.
    expected_reason: str = ""
    actual_reason: str = ""


def _span(start: float | None, end: float | None) -> float | None:
    """The seconds between two steps, or None when either is missing."""
    if start is None or end is None:
        return None
    return round(end - start, 3)


def _judged(seen: CaseObservation) -> CaseObservation:
    """The observation with the outcome dev-org's own notes and attempts give it.

    A split note decides first: an issue that carries one was split, whatever
    became of it afterwards. A merge after more than one ended attempt is a
    merge after a retry. A refused issue stays open, so there the note that
    names its fault is the end. A stopped issue stays open too, and its note
    is the end of it: dev-org starts no more attempts there.
    """
    if _carries(seen, SPLIT):
        return replace(seen, outcome="split")
    if seen.outcome == "merged" and seen.attempts_ended > 1:
        return replace(seen, outcome="merged-after-retry")
    if seen.outcome == PENDING and _carries(seen, STOPPED):
        return replace(seen, outcome="stopped")
    if seen.outcome == PENDING and _fault_named(seen):
        return replace(seen, outcome="refused")
    return seen


def _carries(seen: CaseObservation, kind: str) -> bool:
    """Whether the issue carries a note of dev-org's of this kind."""
    return any(comment_kind(body) == kind for body in seen.comments)


def _fault_named(seen: CaseObservation) -> str:
    """The faults dev-org's newest refusal note names, in the words ``issue-check`` uses, or nothing."""
    codes = newest_not_a_slice_codes(seen.comments) or ()
    return "; ".join(FAULT_WORDS.get(code, code) for code in codes)


def _row(case: ScenarioCase, issue: str, seen: CaseObservation) -> CaseRow:
    """The report row for one case; a refused one passes only for the reason it expects."""
    expected_reason = case.reason if case.outcome == "refused" else ""
    actual_reason = (_fault_named(seen) or NO_REASON) if seen.outcome == "refused" else ""
    return CaseRow(
        key=case.key,
        issue=issue,
        expected=case.outcome,
        actual=seen.outcome,
        passed=(seen.outcome, actual_reason) == (case.outcome, expected_reason),
        pick_to_pr=_span(seen.picked, seen.pr_opened),
        pr_to_green=_span(seen.pr_opened, seen.ci_green),
        green_to_merge=_span(seen.ci_green, seen.merged),
        expected_reason=expected_reason,
        actual_reason=actual_reason,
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
            seen = {key: _judged(watch.observe(number)) for key, number in filed.items()}
            if all(obs.outcome != PENDING for obs in seen.values()) or timed_out():
                break
            loop.look()
    finally:
        loop.stop()
    rows = []
    for case in scenario.cases:
        obs = seen.get(case.key, CaseObservation())
        if obs.outcome == PENDING:
            obs = replace(obs, outcome=TIMED_OUT)
        rows.append(_row(case, filed[case.key], obs))
    return rows


def _seconds(value: float | None) -> str:
    """A span for the text report."""
    return "-" if value is None else f"{value:g}s"


def _with_reason(outcome: str, reason: str) -> str:
    """An outcome for the text report, with the reason behind it when there is one."""
    return f"{outcome} ({reason})" if reason else outcome


def report_text(rows: list[CaseRow]) -> list[str]:
    """The report as lines: one per case, then the count of passes."""
    lines = []
    for row in rows:
        verdict = "pass" if row.passed else "FAIL"
        lines.append(
            f"{verdict} #{row.issue} {row.key}: expected {_with_reason(row.expected, row.expected_reason)},"
            f" actual {_with_reason(row.actual, row.actual_reason)}"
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
