"""Hold an issue whose last three attempts failed one and the same test (issue #3794).

Issue #3526 showed an issue spending a lane on every retry while one test
kept failing. The trace says so: each ``ci.failed_again`` names a pull
request, its head and the tests that failed, and a ``ci.handback`` ties the
pull request to its issue. Each ``delivery.ended`` names its issue, its
attempt and the tests its local checks failed (issue #4030); an end that
names no failing test breaks the run. Once the newest :data:`ATTEMPTS` attempts of one
issue share a failing test, :class:`HoldSameTest` calls the caller's
``hold`` with a comment naming the test and the attempts, and records one
``flow.relieved`` with rule :data:`RULE`.

The hold is the ``stopped`` label, never the owner's label: the groomer gives
the issue its last round on the strongest engine (issues #4496, #4810). When
the caller passes ``note``, the test, its last error and the earlier
approaches go into the issue body, where that round reads them. The ``flow.relieved`` record starts
the issue's count again, so the watch holds it once more only after three
new failures of one test. A hold that cannot be written records
``flow.lesson_failed`` and the watch carries on. Writing the label and the
comment is the caller's job (ADR-DEV-012). :class:`MoveSameTestHold` moves
an older hold that still carries the owner's label onto the same path.

A written hold also records one ``flow.same_test_held`` naming the test and
its message; the failure diagnosis takes that up (issue #4403). On 25.12 the
hold never fired: the red runs named no test until issue #4103 was fixed, and
after that each rework's ``delivery.ended``, its own checks green and its
pull request ready, broke the run between every two red CI runs.

When the attempts failed the test with different messages, such as
``14 == 8`` then ``16 == 8``, the hold also records ``same_test.moving`` and
names the diagnosis ``same-test-moving``: the test likely depends on timing,
and the next attempt is asked to fix the test's double, not the code. On
27.12 issue #5186 was asked to be split by hand for exactly that (issue #5286).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow.ends import issue_of
from dev_org.model.names.labels import STOPPED_LABEL
from dev_org.model.results.junit_results import named_tests

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: How many attempts in a row must fail the same test before the issue is held.
ATTEMPTS = 3

#: The label that sets the issue aside for the groomer, never for the owner (issue #4496).
HOLD_LABEL = STOPPED_LABEL

#: The rule ``flow.relieved`` names for this hold.
RULE = "same-test-keeps-failing"

#: The rule name traces wrote for the same hold before issue #4030; it still starts the count again.
OLD_RULE = "same-test-thrice"

#: What a hold that could not be written records.
FAILED_EVENT = "flow.lesson_failed"

#: What a written hold records for the failure diagnosis, with the test and its message (issue #4403).
HELD_EVENT = "flow.same_test_held"

#: What a hold of a test whose failing message moved between attempts records (issue #5286).
MOVING_EVENT = "same_test.moving"

#: The diagnosis of a test that kept failing the same way.
FAILS_KIND = "same-test-fails"

#: The diagnosis of a test that kept failing with a message that changed between attempts (issue #5286).
MOVING_KIND = "same-test-moving"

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
    #: Each failed test's one-line message, as a red CI run's log gives it (issue #4403).
    messages: Mapping[str, str] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class SameTest:
    """One issue whose newest attempts all failed ``test``."""

    external_id: str
    test: str
    attempts: tuple[Attempt, ...]

    @property
    def message(self) -> str:
        """The newest message the test failed with; empty when no attempt gave one."""
        given = self.messages
        return given[-1] if given else ""

    @property
    def messages(self) -> tuple[str, ...]:
        """Each message the test failed with, oldest first, from the attempts that gave one."""
        return tuple(a.messages[self.test] for a in self.attempts if self.test in a.messages)

    @property
    def moving(self) -> bool:
        """Whether the attempts failed the test with different messages, such as ``14 == 8`` then ``16 == 8``.

        A number that moves between attempts points at a test that depends on
        timing, or that encodes the behaviour the issue changes; it is no sign
        that the issue is too big (issue #5286).
        """
        return len(set(self.messages)) > 1

    @property
    def kind(self) -> str:
        """The diagnosis the hold names for the groomer to read."""
        return MOVING_KIND if self.moving else FAILS_KIND


@dataclass
class _Runs:
    pr_issue: dict[str, str] = field(default_factory=dict)
    attempts: dict[str, list[Attempt]] = field(default_factory=dict)


def _number(item: object) -> str:
    return str(item or "").removeprefix("GH-").removeprefix("#")


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else record


def _names(tests: object) -> frozenset[str]:
    return frozenset(named_tests(tests))


def _messages(given: object) -> dict[str, str]:
    return {str(test): str(text) for test, text in given.items()} if isinstance(given, dict) else {}


def _attempt(payload: Mapping[str, object]) -> Attempt:
    pr, head = _number(payload.get("pr")), str(payload.get("head_sha") or "")
    return Attempt(pr, head, _names(payload.get("tests")), messages=_messages(payload.get("messages")))


def _append(runs: _Runs, issue: str, attempt: Attempt) -> None:
    seen = runs.attempts.setdefault(issue, [])
    if all((a.pr, a.head, a.attempt) != (attempt.pr, attempt.head, attempt.attempt) for a in seen):
        seen.append(attempt)


def _add(runs: _Runs, payload: Mapping[str, object]) -> None:
    attempt = _attempt(payload)
    issue = runs.pr_issue.get(attempt.pr)
    if issue and attempt.tests:
        _append(runs, issue, attempt)


def _awaits_ci(payload: Mapping[str, object]) -> bool:
    """Whether an end passed its own checks and left a ready pull request for CI to judge (issue #4403)."""
    return not payload.get("failing_tests") and bool(payload.get("pr_opened")) and not payload.get("draft")


def _ended(runs: _Runs, record: Mapping[str, object], payload: Mapping[str, object]) -> None:
    """Count one finished attempt; one that names no failing test breaks the issue's run.

    An end that left a ready pull request for CI is not counted: its CI run's
    ``ci.failed_again`` says whether the test passed. On 25.12 each rework of
    PR #4090 ended so, and broke the run between every two red CI runs.
    """
    issue = issue_of(record)
    if issue is None or _awaits_ci(payload):
        return
    name = str(record.get("attempt_id") or payload.get("attempt_id") or record.get("occurred_at") or "")
    tests, messages = _names(payload.get("failing_tests")), _messages(payload.get("messages"))
    _append(runs, str(issue), Attempt(_number(payload.get("pr")), "", tests, name, messages))


def _links(records: Iterable[Mapping[str, object]]) -> dict[str, str]:
    """Each pull request's issue, from every ``ci.handback`` in the trace, read first (issue #4403).

    The loop writes a red run's ``ci.failed_again`` just before the
    ``ci.handback`` that names its issue, so read in order the first red run
    of a pull request had no issue yet and was not counted.
    """
    pairs = ((str(r.get("event_type") or ""), _payload(r)) for r in records)
    return {_number(p.get("pr")): _number(p.get("external_id")) for kind, p in pairs if kind in _LINKS}


def _note(runs: _Runs, record: Mapping[str, object]) -> None:
    kind, payload = str(record.get("event_type") or ""), _payload(record)
    if kind in _LINKS:
        runs.pr_issue[_number(payload.get("pr"))] = _number(payload.get("external_id"))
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
    records = list(records)
    runs = _Runs(pr_issue=_links(records))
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
    lines = [lead, "so the flow watch holds it and the lane moves on. The earlier approaches:", ""]
    lines += [f"- {_where(a)}" for a in run.attempts]
    if run.message:
        lines += ["", f"It last failed with: `{run.message}`"]
    last = "The last round runs on the strongest engine and must take another approach."
    lines += ["", MOVING_BRIEF if run.moving else last]
    back = f"The groomer takes it back with the diagnosis `{run.kind}`;"
    lines += ["", f"{back} remove `{HOLD_LABEL}` to retry now."]
    return "\n".join(lines)


#: What the next attempt reads when the failing number moved between attempts (issue #5286).
MOVING_BRIEF = (
    "The failing number changed between attempts, so the test likely depends on timing "
    "or on the behaviour this issue changes. That is no sign the issue is too big. "
    "Fix the test's double, not the code."
)


def _messages_seen(run: SameTest) -> list[str]:
    """The lines naming each message a moving test failed with, oldest first."""
    seen = list(dict.fromkeys(run.messages))
    return ["", "It failed with a different message in different attempts:", ""] + [f"- `{m}`" for m in seen]


#: The markers around the failure section a hold writes into the issue body (issue #4810).
BODY_START = "<!-- dev-org:same-test -->"
BODY_END = "<!-- /dev-org:same-test -->"


def failure_section(run: SameTest) -> str:
    """The issue body's section the last round reads: the test, its last error, the earlier approaches."""
    lines = [BODY_START, "## The test that keeps failing", "", f"`{run.test}` failed in each attempt below."]
    if run.moving:
        lines += _messages_seen(run)
    elif run.message:
        lines += ["", f"Its last error: `{run.message}`"]
    lines += ["", "The earlier approaches, each of which failed it:", ""]
    lines += [f"- {_where(a)}" for a in run.attempts]
    lines += ["", MOVING_BRIEF if run.moving else "Take another approach than these.", BODY_END]
    return "\n".join(lines)


def moving_record(run: SameTest) -> dict[str, object]:
    """The ``same_test.moving`` payload: the issue, the test and each message it failed with (issue #5286)."""
    return {"issue": run.external_id, "test": run.test, "messages": list(dict.fromkeys(run.messages))}


def with_failure(body: str, section: str) -> str:
    """``body`` with ``section`` in place of an earlier one, or added at its end."""
    head, start, rest = body.partition(BODY_START)
    tail = rest.partition(BODY_END)[2] if start else ""
    return f"{head.rstrip()}\n\n{section}{tail}".lstrip()


def relieved_record(run: SameTest) -> dict[str, object]:
    """The ``flow.relieved`` payload for one held issue."""
    attempts = [{"pr": a.pr, "head_sha": a.head, "attempt": a.attempt} for a in run.attempts]
    return {
        "rule": RULE,
        "item": run.external_id,
        "frees": [],
        "evidence": {"test": run.test, "attempts": attempts},
    }


def held_record(run: SameTest) -> dict[str, object]:
    """The ``flow.same_test_held`` payload the failure diagnosis takes up (issue #4403).

    Its ``reason`` names the test and its message, so the diagnosis starts
    from the failure instead of the held issue waiting for a person alone.
    """
    reason = f"`{run.test}` failed in each of the last {len(run.attempts)} attempts"
    return {
        "issue": run.external_id,
        "test": run.test,
        "message": run.message,
        "reason": f"{reason}: {run.message}" if run.message else reason,
    }


@dataclass
class HoldSameTest:
    """Once per watch pass: hold each issue whose last attempts failed one test."""

    read: Callable[[], list[dict[str, object]]]
    hold: Callable[[str, str], None]
    emit: Callable[[str, dict[str, object]], None]
    limit: int = ATTEMPTS
    #: Writes the failure section into the issue body, when the caller can (issue #4810).
    note: Callable[[str, str], None] | None = None

    def step(self) -> list[str]:
        """Hold what is due this pass, and return the issues held."""
        return [run.external_id for run in same_test_runs(self.read(), self.limit) if self._held(run)]

    def _held(self, run: SameTest) -> bool:
        try:
            self.hold(run.external_id, hold_comment(run))
            if self.note is not None:
                self.note(run.external_id, failure_section(run))
        except (RuntimeError, OSError, ValueError) as error:  # a failed hold must not stop the loop
            self.emit(FAILED_EVENT, {"rule": RULE, "item": run.external_id, "error": str(error)})
            return False
        self.emit(_RELIEVED, relieved_record(run))
        self.emit(HELD_EVENT, held_record(run))
        if run.moving:
            self.emit(MOVING_EVENT, moving_record(run))
        return True


#: What a hold moved off the owner's label records (issue #4810).
MOVED_EVENT = "flow.same_test_moved"

#: The trace kinds the move of old holds reads.
MOVE_EVENTS = (_RELIEVED,)


def _held_item(record: Mapping[str, object]) -> str:
    body = _payload(record)
    if record.get("event_type") != _RELIEVED or body.get("rule") not in _RULES:
        return ""
    return str(body.get("item") or "")


def held_issues(records: Iterable[Mapping[str, object]]) -> list[str]:
    """Each issue the same-test rule held, in the order first held."""
    items = (_held_item(r) for r in records)
    return list(dict.fromkeys(item for item in items if item))


@dataclass
class MoveSameTestHold:
    """Once per watch pass: move each same-test hold that waits on a person to the groomer (issue #4810).

    Before issue #4496 this hold labelled its issue the owner's label, and the
    loop skipped it as waiting for a person. The caller's ``move`` swaps that
    label for ``stopped``, so the groomer gives the issue its last round.
    """

    read: Callable[[], list[dict[str, object]]]
    #: Whether an issue still waits on a person; the caller knows the label.
    waits: Callable[[str], bool]
    move: Callable[[str], None]
    emit: Callable[[str, dict[str, object]], None]

    def step(self) -> list[str]:
        """Move what waits on a person, and return the issues moved."""
        due = [item for item in held_issues(self.read()) if self.waits(item)]
        for item in due:
            self.move(item)
            self.emit(MOVED_EVENT, {"item": item, "rule": RULE})
        return due


__all__ = [
    "ATTEMPTS",
    "BODY_END",
    "BODY_START",
    "EVENTS",
    "FAILED_EVENT",
    "FAILS_KIND",
    "HELD_EVENT",
    "HOLD_LABEL",
    "MOVED_EVENT",
    "MOVE_EVENTS",
    "MOVING_BRIEF",
    "MOVING_EVENT",
    "MOVING_KIND",
    "OLD_RULE",
    "RULE",
    "Attempt",
    "HoldSameTest",
    "MoveSameTestHold",
    "SameTest",
    "failure_section",
    "held_issues",
    "held_record",
    "hold_comment",
    "moving_record",
    "relieved_record",
    "same_test_runs",
    "with_failure",
]
