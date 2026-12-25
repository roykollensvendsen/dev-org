"""Hold an issue whose last three attempts failed one and the same test (issue #3794).

Issue #3526 showed an issue spending a lane on every retry while one test
kept failing. The trace says so: each ``ci.failed_again`` names a pull
request, its head and the tests that failed, and a ``ci.handback`` ties the
pull request to its issue. Once the newest :data:`ATTEMPTS` attempts of one
issue share a failing test, :class:`HoldSameTest` calls the caller's
``hold`` with a comment naming the test and the attempts, and records one
``flow.relieved`` with rule :data:`RULE`.

The hold is a label a person removes. The ``flow.relieved`` record starts
the issue's count again, so the watch holds it once more only after three
new failures of one test. A hold that cannot be written records
``flow.lesson_failed`` and the watch carries on. Writing the label and the
comment is the caller's job (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.labels import NEEDS_HUMAN_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: How many attempts in a row must fail the same test before the issue is held.
ATTEMPTS = 3

#: The label that holds the issue; the board does not pick an issue that has it.
HOLD_LABEL = NEEDS_HUMAN_LABEL

#: The rule ``flow.relieved`` names for this hold.
RULE = "same-test-thrice"

#: What a hold that could not be written records.
FAILED_EVENT = "flow.lesson_failed"

_FAILED = "ci.failed_again"
_LINKS = ("ci.handback",)
_RELIEVED = "flow.relieved"

#: The trace kinds this watch reads.
EVENTS = (_FAILED, *_LINKS, _RELIEVED)


@dataclass(frozen=True)
class Attempt:
    """One red attempt: its pull request, its head, and the tests that failed."""

    pr: str
    head: str
    tests: frozenset[str]


@dataclass(frozen=True)
class SameTest:
    """One issue whose newest attempts all failed ``test``."""

    external_id: str
    test: str
    attempts: tuple[Attempt, ...]


@dataclass
class _Runs:
    pr_issue: dict[str, str] = field(default_factory=dict)
    attempts: dict[str, list[Attempt]] = field(default_factory=dict)


def _number(item: object) -> str:
    return str(item or "").removeprefix("GH-").removeprefix("#")


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else record


def _attempt(payload: Mapping[str, object]) -> Attempt:
    tests = payload.get("tests")
    names = frozenset(str(t) for t in tests) if isinstance(tests, list) else frozenset()
    return Attempt(_number(payload.get("pr")), str(payload.get("head_sha") or ""), names)


def _add(runs: _Runs, payload: Mapping[str, object]) -> None:
    attempt = _attempt(payload)
    issue = runs.pr_issue.get(attempt.pr)
    if not issue or not attempt.tests:
        return
    seen = runs.attempts.setdefault(issue, [])
    if all((a.pr, a.head) != (attempt.pr, attempt.head) for a in seen):
        seen.append(attempt)


def _note(runs: _Runs, record: Mapping[str, object]) -> None:
    kind, payload = str(record.get("event_type") or ""), _payload(record)
    if kind in _LINKS:
        runs.pr_issue[_number(payload.get("pr"))] = _number(payload.get("external_id"))
    elif kind == _RELIEVED and payload.get("rule") == RULE:
        runs.attempts.pop(_number(payload.get("item")), None)
    elif kind == _FAILED:
        _add(runs, payload)


def _shared(issue: str, attempts: list[Attempt], limit: int) -> SameTest | None:
    newest = attempts[-limit:]
    if len(newest) < limit:
        return None
    common = frozenset.intersection(*(a.tests for a in newest))
    return SameTest(issue, min(common), tuple(newest)) if common else None


def same_test_runs(records: Iterable[Mapping[str, object]], limit: int = ATTEMPTS) -> list[SameTest]:
    """Each issue whose newest ``limit`` attempts since its last hold all failed one test."""
    runs = _Runs()
    for record in records:
        _note(runs, record)
    found = (_shared(issue, attempts, limit) for issue, attempts in runs.attempts.items())
    return [run for run in found if run is not None]


def hold_comment(run: SameTest) -> str:
    """The one comment that tells a person which test failed and in which attempts."""
    count = len(run.attempts)
    lead = f"The test `{run.test}` failed in each of the last {count} attempts at this issue,"
    lines = [lead, "so the flow watch holds it and the lane moves on:", ""]
    lines += [f"- PR #{a.pr} at `{a.head[:12] or 'unknown head'}`" for a in run.attempts]
    lines += ["", f"Say how the approach should pass this test, then remove `{HOLD_LABEL}`."]
    return "\n".join(lines)


def relieved_record(run: SameTest) -> dict[str, object]:
    """The ``flow.relieved`` payload for one held issue."""
    attempts = [{"pr": a.pr, "head_sha": a.head} for a in run.attempts]
    return {
        "rule": RULE,
        "item": run.external_id,
        "frees": [],
        "evidence": {"test": run.test, "attempts": attempts},
    }


@dataclass
class HoldSameTest:
    """Once per watch pass: hold each issue whose last attempts failed one test."""

    read: Callable[[], list[dict[str, object]]]
    hold: Callable[[str, str], None]
    emit: Callable[[str, dict[str, object]], None]
    limit: int = ATTEMPTS

    def step(self) -> list[str]:
        """Hold what is due this pass, and return the issues held."""
        return [run.external_id for run in same_test_runs(self.read(), self.limit) if self._held(run)]

    def _held(self, run: SameTest) -> bool:
        try:
            self.hold(run.external_id, hold_comment(run))
        except (RuntimeError, OSError, ValueError) as error:  # a failed hold must not stop the loop
            self.emit(FAILED_EVENT, {"rule": RULE, "item": run.external_id, "error": str(error)})
            return False
        self.emit(_RELIEVED, relieved_record(run))
        return True


__all__ = [
    "ATTEMPTS",
    "EVENTS",
    "FAILED_EVENT",
    "HOLD_LABEL",
    "RULE",
    "Attempt",
    "HoldSameTest",
    "SameTest",
    "hold_comment",
    "same_test_runs",
]
