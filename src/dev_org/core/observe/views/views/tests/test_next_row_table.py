"""The next-step line and the needs block of every delivery state (issue #2598)."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast

import pytest

from dev_org.core.observe.views.views.issue_state import MARKS
from dev_org.core.observe.views.views.needs import _Needs, _needs_for, _next_row
from dev_org.core.observe.views.views.needs_facts import _Facts

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.core.observe.log.log import LogRecord

_NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
_ISSUE = 7


@dataclass(frozen=True)
class _Record:
    """The parts of a log record the two functions read."""

    event_type: str = ""
    text: str = ""
    payload: dict[str, object] = field(default_factory=dict)
    issue: int | None = _ISSUE
    attempt: int | None = 1


def _log(*records: _Record) -> list[LogRecord]:
    return cast("list[LogRecord]", list(records))


def _one(record: _Record) -> LogRecord:
    return cast("LogRecord", record)


def _finished(text: str = "", **payload: object) -> _Record:
    return _Record("delivery.finished", text, payload)


def _idle(waiting: object, held_by: object) -> _Record:
    return _Record("loop.idle", payload={"waiting": waiting, "held_by": held_by}, issue=None)


_BASE = _Facts(
    state="ready",
    need_kind=None,
    started=None,
    finished=None,
    open_ask=None,
    current_attempt=1,
    failures=1,
    of_limit=3,
    pr_number=None,
    protected=False,
    engine_done=False,
    pause=None,
    loop_stopped=False,
)
_RUNNING = replace(_BASE, state="running")
_CHECKING = replace(_BASE, state="checking", pr_number=22)
_NEEDS_YOU = replace(_BASE, state="needs you")
_WAITING = replace(_BASE, state="waiting")
_PAUSE = _one(_Record("loop.paused", "no credit left; since 09:28", {"reason": "no_credit"}))
_PAUSED = replace(_WAITING, pause=_PAUSE)

_NEXT_CASES: list[tuple[str, _Facts, str]] = [
    ("ready", _BASE, "unknown"),
    ("running", _RUNNING, "engine turn, then local checks"),
    ("running, engine done", replace(_RUNNING, engine_done=True), "local checks, then push"),
    ("running, loop stopped", replace(_RUNNING, loop_stopped=True), "runs on after the stop; no merge"),
    ("quiet", replace(_BASE, state="quiet"), "wait for a sign of life"),
    ("checking", _CHECKING, "checks on PR #22, then merge"),
    ("checking, protected", replace(_CHECKING, protected=True), "checks on PR #22, then your approval"),
    ("checking, no number", replace(_CHECKING, pr_number=None), "checks, then merge"),
    ("checking, loop stopped", replace(_CHECKING, loop_stopped=True), "no merge until dev-org start"),
    ("needs you, question", replace(_NEEDS_YOU, need_kind="question"), "nothing until you answer"),
    ("needs you, approval", replace(_NEEDS_YOU, need_kind="approval"), "nothing until you approve"),
    (
        "needs you, stopped",
        replace(_NEEDS_YOU, need_kind="stopped"),
        "set aside: nothing more starts",
    ),
    ("needs you, other kind", replace(_NEEDS_YOU, need_kind="budget"), "unknown"),
    ("partial", replace(_BASE, state="partial", need_kind="split"), "nothing until you approve"),
    ("partial, no kind", replace(_BASE, state="partial"), "nothing until you approve"),
    ("failed", replace(_BASE, state="failed"), "attempt 2 follows, 1 of 3 failed"),
    (
        "failed, no attempt named",
        replace(_BASE, state="failed", current_attempt=None),
        "attempt 2 follows, 1 of 3 failed",
    ),
    ("waiting, loop paused", _PAUSED, "attempt 2 when the loop resumes"),
    ("waiting, loop stopped", replace(_WAITING, loop_stopped=True), "attempt 2 when the loop resumes"),
    ("waiting, nothing known", _WAITING, "unknown"),
    ("waiting, says what follows", replace(_WAITING, finished=_one(_finished(next="soon"))), "soon"),
    ("done", replace(_BASE, state="done"), "nothing: the delivery has ended"),
]

_ON_12 = _finished(next="attempt 2 when #12 merges")
_WAIT_CASES: list[tuple[str, _Facts, list[_Record], str]] = [
    ("the end names it", _WAITING, [_ON_12], "attempt 2 when #12 merges"),
    ("the newest end counts", _WAITING, [_ON_12, _finished()], "unknown"),
    ("the loop names it", _WAITING, [_finished(next="soon"), _idle([7], [9, 8])], "attempt 2 when #9 merges"),
    ("the end goes first", _WAITING, [_ON_12, _idle([7], [9])], "attempt 2 when #12 merges"),
    ("the newest idle goes first", _WAITING, [_idle([7], [9]), _idle([7], [8])], "attempt 2 when #8 merges"),
    (
        "an idle for others is passed",
        _WAITING,
        [_idle([7], [9]), _idle([5], [8])],
        "attempt 2 when #9 merges",
    ),
    ("an empty idle is passed", _WAITING, [_idle([7], [9]), _idle([7], [])], "attempt 2 when #9 merges"),
    ("an odd idle ends the search", _WAITING, [_idle([7], [9]), _idle([7], ["x"])], "unknown"),
    ("an idle without lists", _WAITING, [_idle(None, None)], "unknown"),
    ("before a stop", replace(_WAITING, loop_stopped=True), [_ON_12], "attempt 2 when #12 merges"),
    ("after a pause", _PAUSED, [_ON_12], "attempt 2 when the loop resumes"),
]

_NOTHING = _Needs(bar="-- #7 needs nothing from you")
_LOOK = (("look, or wait", "dev-org transcript 7"),)
_CREDIT = (("add credit at the provider, then:", "dev-org start"),)
_ACCESS = (("fix the key at the provider, then:", "resume it"),)
_PAUSE_BAR = "-- the loop needs you: it is paused"


def _paused(text: str, **payload: object) -> _Facts:
    return replace(_WAITING, pause=_one(_Record("loop.paused", text, payload)))


def _ended(state: str, text: str, attempt: int | None = 1) -> _Facts:
    finished = _one(replace(_finished(text), attempt=attempt))
    return replace(_BASE, state=state, finished=finished, current_attempt=2)


_NEEDS_CASES: list[tuple[str, _Facts, _Needs]] = [
    ("ready", _BASE, _NOTHING),
    ("running", _RUNNING, _NOTHING),
    ("running, loop stopped", replace(_RUNNING, loop_stopped=True), _NOTHING),
    ("running, loop paused", replace(_RUNNING, pause=_PAUSE), _NOTHING),
    ("checking", _CHECKING, _NOTHING),
    ("done", replace(_BASE, state="done"), _NOTHING),
    ("quiet", replace(_BASE, state="quiet"), replace(_NOTHING, commands=_LOOK)),
    (
        "needs you",
        replace(_NEEDS_YOU, need_kind="approval", pause=_PAUSE),
        _Needs("-- #7 needs you: an approval", "", (("then approve", "dev-org approve 7"),)),
    ),
    (
        "partial",
        replace(_BASE, state="partial", need_kind="split"),
        _Needs(
            "-- #7 needs you: a split",
            "Out of time with work unfinished (claimed).",
            (("read the proposed split", "dev-org show 7"), ("then say yes", "dev-org approve 7")),
        ),
    ),
    ("failed, no end", replace(_BASE, state="failed"), _NOTHING),
    (
        "failed",
        _ended("failed", "attempt 1 after 4m: tests are red"),
        replace(_NOTHING, sentences="Attempt 1 failed: tests are red."),
    ),
    (
        "failed, no reason",
        _ended("failed", "", None),
        replace(_NOTHING, sentences="Attempt 2 failed: it failed."),
    ),
    (
        "waiting",
        _ended("waiting", "no network!"),
        replace(_NOTHING, sentences="Attempt 1 stopped: no network!"),
    ),
    ("waiting, no end", _WAITING, _NOTHING),
    (
        "paused, no credit",
        _PAUSED,
        _Needs(_PAUSE_BAR, "No credit left. #7 keeps its work and waits.", _CREDIT),
    ),
    (
        "paused, no access",
        _paused("", reason="no_access", resumes="resume it"),
        _Needs(_PAUSE_BAR, "No access. #7 keeps its work and waits.", _ACCESS),
    ),
    (
        "paused, resumes by itself",
        _paused("too many calls!", reason="rate_limit"),
        _Needs(_PAUSE_BAR, "Too many calls! #7 keeps its work and waits."),
    ),
    ("paused, no words", _paused(""), _Needs(_PAUSE_BAR, " #7 keeps its work and waits.")),
]

_ONLY_VIEW = "Only this view is affected: the delivery does not run through it."
_BROKEN_CASES = [
    (None, "The log store has refused the connection since 11:00."),
    ("Refused since 10:00", "Refused since 10:00."),
    ("Refused since 10:00!", "Refused since 10:00!"),
]


@pytest.mark.parametrize(("facts", "expected"), [c[1:] for c in _NEXT_CASES], ids=[c[0] for c in _NEXT_CASES])
def test_each_state_has_its_next_step_line(facts: _Facts, expected: str) -> None:
    assert _next_row([], [], facts, _ISSUE) == expected


@pytest.mark.parametrize(
    ("facts", "records", "expected"), [c[1:] for c in _WAIT_CASES], ids=[c[0] for c in _WAIT_CASES]
)
def test_a_wait_on_another_issue_names_it(facts: _Facts, records: Sequence[_Record], expected: str) -> None:
    own = _log(*(record for record in records if record.issue == _ISSUE))
    assert _next_row(_log(*records), own, facts, _ISSUE) == expected


@pytest.mark.parametrize(
    ("facts", "expected"), [c[1:] for c in _NEEDS_CASES], ids=[c[0] for c in _NEEDS_CASES]
)
def test_each_state_has_its_needs_block(facts: _Facts, expected: _Needs) -> None:
    assert _needs_for(facts, _ISSUE, broken_since=None, log_error=None, read_at=_NOW) == expected


@pytest.mark.parametrize(("log_error", "first"), _BROKEN_CASES)
def test_a_view_that_cannot_read_the_log_says_so_first(log_error: str | None, first: str) -> None:
    facts = replace(_NEEDS_YOU, need_kind="question")
    broken = _NOW.replace(hour=11)
    assert _needs_for(facts, _ISSUE, broken_since=broken, log_error=log_error, read_at=_NOW) == _Needs(
        "-- the view cannot read the log", f"{first} {_ONLY_VIEW}", (("find the cause", "dev-org doctor"),)
    )


def test_every_state_word_is_pinned_in_both_tables() -> None:
    """A state added to the vocabulary must get its line here too."""
    assert {facts.state for _, facts, _ in _NEXT_CASES} == set(MARKS)
    assert {facts.state for _, facts, _ in _NEEDS_CASES} == set(MARKS)
