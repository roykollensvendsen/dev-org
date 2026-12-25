"""Hold an issue whose last three attempts failed one and the same test (issue #3794).

Issue #3526 showed an issue spending a lane on every retry while one test
kept failing. The trace says so: each ``ci.failed_again`` names a pull
request, its head and the tests that failed, and a ``ci.handback`` ties the
pull request to its issue; the loop writes the red run just before its
hand-back, so a red run waits for that tie (issue #4403). Each ``delivery.ended`` names its issue, its
attempt and the tests its local checks failed (issue #4030); an end that
names no failing test breaks the run, unless a red CI run of the issue
follows it: a rework whose local checks passed and whose CI then failed
did not pass (issue #4403). Once the newest :data:`ATTEMPTS` attempts of one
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

from dev_org.core.flow.ends import issue_of
from dev_org.core.labels import NEEDS_HUMAN_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: How many attempts in a row must fail the same test before the issue is held.
ATTEMPTS = 3

#: The label that holds the issue; the board does not pick an issue that has it.
HOLD_LABEL = NEEDS_HUMAN_LABEL

#: The rule ``flow.relieved`` names for this hold.
RULE = "same-test-keeps-failing"

#: The rule name traces wrote for the same hold before issue #4030; it still starts the count again.
OLD_RULE = "same-test-thrice"

#: What a hold that could not be written records.
FAILED_EVENT = "flow.lesson_failed"

#: What a written hold records for the failure diagnosis: the issue, the test and its message.
HELD_EVENT = "flow.same_test_held"

_FAILED = "ci.failed_again"
_ENDED = "delivery.ended"
_LINKS = ("ci.handback",)
_RELIEVED = "flow.relieved"
_RULES = frozenset({RULE, OLD_RULE})

#: The trace kinds this watch reads.
EVENTS = (_FAILED, _ENDED, *_LINKS, _RELIEVED)


@dataclass(frozen=True)
class Attempt:
    """One red attempt: its pull request, its head or attempt, and the tests that failed."""

    pr: str
    head: str
    tests: frozenset[str]
    #: The attempt id a ``delivery.ended`` names; empty for a red CI run.
    attempt: str = ""
    #: Each failed test with the message its log gave, for a red CI run (issue #4403).
    messages: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class SameTest:
    """One issue whose newest attempts all failed ``test``."""

    external_id: str
    test: str
    attempts: tuple[Attempt, ...]

    @property
    def message(self) -> str:
        """The newest message a log gave for ``test``; empty when none did."""
        found = [text for a in self.attempts for name, text in a.messages if name == self.test and text]
        return found[-1] if found else ""


@dataclass
class _Runs:
    pr_issue: dict[str, str] = field(default_factory=dict)
    attempts: dict[str, list[Attempt]] = field(default_factory=dict)
    #: Red CI runs of a pull request no ``ci.handback`` has tied to an issue yet.
    unlinked: dict[str, list[Attempt]] = field(default_factory=dict)


def _number(item: object) -> str:
    return str(item or "").removeprefix("GH-").removeprefix("#")


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else record


def _names(tests: object) -> frozenset[str]:
    return frozenset(str(t) for t in tests) if isinstance(tests, list) else frozenset()


def _messages(raw: object) -> tuple[tuple[str, str], ...]:
    return tuple((str(k), str(v)) for k, v in raw.items()) if isinstance(raw, dict) else ()


def _attempt(payload: Mapping[str, object]) -> Attempt:
    head, tests = str(payload.get("head_sha") or ""), _names(payload.get("tests"))
    return Attempt(_number(payload.get("pr")), head, tests, messages=_messages(payload.get("messages")))


def _append(runs: _Runs, issue: str, attempt: Attempt) -> None:
    seen = runs.attempts.setdefault(issue, [])
    if all((a.pr, a.head, a.attempt) != (attempt.pr, attempt.head, attempt.attempt) for a in seen):
        seen.append(attempt)


def _add_red(runs: _Runs, issue: str, attempt: Attempt) -> None:
    """Count one red CI run; the rework that ended clean before it only looked green locally."""
    seen = runs.attempts.setdefault(issue, [])
    while seen and seen[-1].attempt and not seen[-1].tests:
        seen.pop()
    _append(runs, issue, attempt)


def _add(runs: _Runs, payload: Mapping[str, object]) -> None:
    attempt = _attempt(payload)
    if not attempt.tests:
        return
    issue = runs.pr_issue.get(attempt.pr)
    if issue:
        _add_red(runs, issue, attempt)
    else:
        runs.unlinked.setdefault(attempt.pr, []).append(attempt)


def _link(runs: _Runs, payload: Mapping[str, object]) -> None:
    """Tie a pull request to its issue, and count its red runs written before the tie."""
    pr, issue = _number(payload.get("pr")), _number(payload.get("external_id"))
    runs.pr_issue[pr] = issue
    for attempt in runs.unlinked.pop(pr, []):
        _add_red(runs, issue, attempt)


def _ended(runs: _Runs, record: Mapping[str, object], payload: Mapping[str, object]) -> None:
    """Count one finished attempt; one that names no failing test breaks the issue's run."""
    issue = issue_of(record)
    if issue is None:
        return
    name = str(record.get("attempt_id") or payload.get("attempt_id") or record.get("occurred_at") or "")
    _append(
        runs, str(issue), Attempt(_number(payload.get("pr")), "", _names(payload.get("failing_tests")), name)
    )


def _note(runs: _Runs, record: Mapping[str, object]) -> None:
    kind, payload = str(record.get("event_type") or ""), _payload(record)
    if kind in _LINKS:
        _link(runs, payload)
    elif kind == _RELIEVED and payload.get("rule") in _RULES:
        runs.attempts.pop(_number(payload.get("item")), None)
    elif kind == _FAILED:
        _add(runs, payload)
    elif kind == _ENDED:
        _ended(runs, record, payload)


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


def _where(attempt: Attempt) -> str:
    """One attempt as the comment names it: its attempt id, or its pull request and head."""
    if attempt.attempt:
        return f"attempt `{attempt.attempt}`" + (f" (PR #{attempt.pr})" if attempt.pr else "")
    return f"PR #{attempt.pr} at `{attempt.head[:12] or 'unknown head'}`"


def hold_comment(run: SameTest) -> str:
    """The one comment that tells a person which test failed and in which attempts."""
    count = len(run.attempts)
    lead = f"The test `{run.test}` failed in each of the last {count} attempts at this issue,"
    lines = [lead, "so the flow watch holds it and the lane moves on:", ""]
    lines += [f"- {_where(a)}" for a in run.attempts]
    lines += ["", f"The newest failure says: {run.message}"] if run.message else []
    lines += ["", "The failure diagnosis looks for the cause of this failure."]
    lines += ["", f"Say how the approach should pass this test, then remove `{HOLD_LABEL}`."]
    return "\n".join(lines)


def relieved_record(run: SameTest) -> dict[str, object]:
    """The ``flow.relieved`` payload for one held issue."""
    attempts = [{"pr": a.pr, "head_sha": a.head, "attempt": a.attempt} for a in run.attempts]
    return {
        "rule": RULE,
        "item": run.external_id,
        "frees": [],
        "evidence": {"test": run.test, "message": run.message, "attempts": attempts},
    }


def held_record(run: SameTest) -> dict[str, object]:
    """The :data:`HELD_EVENT` payload, the failure the diagnosis reads (issue #4403).

    ``reason`` is the outcome the diagnosis gives its session: the test and its message.
    """
    reason = f"{run.test} failed in {len(run.attempts)} attempts in a row: {run.message or '(no message)'}"
    return {"issue": run.external_id, "test": run.test, "message": run.message, "reason": reason}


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
        # The loop's sink hands this failure to the failure diagnosis (issue #4403).
        self.emit(HELD_EVENT, held_record(run))
        return True


__all__ = [
    "ATTEMPTS",
    "EVENTS",
    "FAILED_EVENT",
    "HELD_EVENT",
    "HOLD_LABEL",
    "OLD_RULE",
    "RULE",
    "Attempt",
    "HoldSameTest",
    "SameTest",
    "held_record",
    "hold_comment",
    "relieved_record",
    "same_test_runs",
]
