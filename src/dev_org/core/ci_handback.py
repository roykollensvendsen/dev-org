"""Hand a red CI run on an open pull request back to the engine (issue #1350).

On 17 December PR #1343 (issue #1335) failed one test in CI only, and the
loop logged "it already has an open PR" each cycle for twenty minutes until
the supervisor fixed it by hand. The local checks hand-back
(``core.checks_handback``) covers only a delivery's own checks, and the
review retry (``core.review_retry``) only a review that asks for changes.

This module holds the decision for the gap between them. A source callable
(wired by the caller over its gateway, ADR-DEV-012) reports the PR's red
run, if any. A red run on the PR's current head, with nothing still running,
gives the engine one more turn with the failed job's log tail, at most
:data:`MAX_TURNS` times per PR. The next red run after that calls ``give_up``
(the PR becomes a ``partial`` draft with a comment) and releases the issue
for a fresh pick. The turn itself rides the review retry's path: this step
answers with a :class:`SentBack` carrying its own event and heading.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from dev_org.core.ci_rerun_skip import (
    RERUN_REFUSED_EVENT,
    RERUN_SKIPPED_EVENT,
    already_failed_locally,
    permission_refused,
)
from dev_org.core.ci_unreachable import (
    NEEDS_YOU,
    UNREACHABLE_EVENT,
    UNREACHABLE_RERUN_EVENT,
    UnreachableReruns,
    stuck_comment,
    unreachable,
)
from dev_org.core.red_runs import MAX_TURNS, RedRun, give_up_comment, known_red, red_run
from dev_org.core.repeated_red import REPEAT_HELD_EVENT, RepeatedRed, failure_lines, repeat_note, signature
from dev_org.core.sent_back import Review, SentBack

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from dev_org.core.board import BoardIssue

#: The heading the failed job's log is put under in the engine's brief.
CI_HEADING = "## CI failure to fix"

#: The event each hand-back writes, and the one the give-up writes.
CI_EVENT = "ci.handback"
GAVE_UP_EVENT = "ci.handback_gave_up"

#: How many lines of the failed job's log the engine reads.
TAIL_LINES = 80

_COLOUR = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

#: A pytest summary line naming one failed test: ``FAILED tests/test_x.py::test_y - ...``.
_FAILED_TEST = re.compile(r"(?:^|\s)(?:FAILED|ERROR) (\S+::\S+)")

#: A cargo result line naming one failed test: ``test parser::tests::x ... FAILED`` (issue #3286).
#: Cargo's indented ``failures:`` list repeats the names; it has no ``...`` and is not read.
_CARGO_FAILED_TEST = re.compile(r"(?:^|\s)test (\S+)(?: - should panic)? \.\.\. FAILED\b")

#: The events of the rerun and the main check before a hand-back (issue #1383).
RERUN_EVENT = "ci.rerun"
MAIN_FAILURE_EVENT = "ci.main_failure"
FAILED_AGAIN_EVENT = "ci.failed_again"
#: A hand-back whose log says FAILED but names no test, counted by the flow watch (issue #4195).
UNNAMED_EVENT = "ci.handback_unnamed"
_FAILED_WORD = re.compile(r"\bFAILED\b")

#: The events of a PR red from main, brought up to date once main is fixed, or refused (issue #3346).
MAIN_FIXED_EVENT = "ci.main_fixed"
REFRESH_FAILED_EVENT = "ci.main_fixed_refresh_failed"


#: Each PR head whose failed jobs were rerun once in this process, shared by the loop's
#: red-CI step and the merge step's sweep, so neither repeats the other's rerun (issue #3078).
RERUN_HEADS: set[tuple[str, str]] = set()


def rerun_attempt(red: RedRun) -> bool:
    """Whether the red run is a rerun itself, on its second attempt or later (issue #3343)."""
    return red.attempt.isdigit() and int(red.attempt) > 1


def failing_tests(log: str) -> tuple[str, ...]:
    """The pytest or cargo test ids a job log names as failed, in order, each once.

    pytest's ``FAILED <file>::<test>`` lines since issue #1383, cargo's
    ``test <path> ... FAILED`` lines since issue #3286.
    """
    names: dict[str, None] = {}
    for line in _COLOUR.sub("", log).splitlines():
        match = _FAILED_TEST.search(line) or _CARGO_FAILED_TEST.search(line)
        if match:
            names[match.group(1)] = None
    return tuple(names)


#: A pytest summary line with its message: ``FAILED tests/test_x.py::test_y - AssertionError: ...``.
_FAILED_MESSAGE = re.compile(r"(?:^|\s)(?:FAILED|ERROR) (\S+::\S+) - (.+)$")


def failure_messages(log: str) -> dict[str, str]:
    """Each failed pytest test's one-line message from its summary line, the first kept (issue #4403)."""
    messages: dict[str, str] = {}
    for line in _COLOUR.sub("", log).splitlines():
        match = _FAILED_MESSAGE.search(line)
        if match:
            messages.setdefault(match.group(1), match.group(2).strip())
    return messages


def failed_tests_in(logs: Iterable[str]) -> list[str]:
    """The failed test ids named across several job logs, log by log (issue #1895)."""
    return [name for log in logs for name in failing_tests(log)]


def main_failures_from(logs: Callable[[], Iterable[str]]) -> Callable[[], list[str]]:
    """The tests main's latest run failed, read from the logs a gateway hands back (issue #1895)."""
    return lambda: failed_tests_in(logs())


def unnamed(log: str) -> bool:
    """Whether a log says ``FAILED`` yet names no failed test, so its hand-back names none (issue #4195)."""
    clean = _COLOUR.sub("", log)
    return not failing_tests(clean) and _FAILED_WORD.search(clean) is not None


def log_tail(log: str, lines: int = TAIL_LINES) -> str:
    """The last ``lines`` lines of a job log, with terminal colour codes removed."""
    return "\n".join(_COLOUR.sub("", log).splitlines()[-lines:])


@dataclass
class CiHandback:
    """The loop's red-CI step, asked once per issue as the review retry asks.

    ``source`` answers an issue's red run or None; ``give_up`` marks the PR
    ``partial`` and comments on it once its turns are spent. ``turns`` counts
    the hand-backs per PR; each red run (its PR, head, run and attempt) is
    handled once.

    Before a hand-back (issue #1383), ``rerun`` asks for the failed jobs to run
    once more on the same head; only a second red run goes back to the
    engine. ``main_failures`` answers the tests main's latest run failed; a
    red run whose failing tests all failed there too is main's, never handed
    back. ``emit`` writes each such decision to the trace with the tests.
    """

    source: Callable[[BoardIssue], RedRun | None]
    give_up: Callable[[RedRun], None]
    rerun: Callable[[RedRun], None] | None = None
    main_failures: Callable[[], Iterable[str]] | None = None
    emit: Callable[[str, dict[str, object]], None] | None = None
    #: Told ``(issue, pr, failing tests)`` when a draft is released red (issue #1560).
    released: Callable[[str, str, tuple[str, ...]], None] | None = None
    #: A run that never reached GitHub is rerun apart from the turns (issue #1677);
    #: ``stuck`` is told ``(pr, comment)`` to put it in Needs you once its reruns are spent.
    unreachable: UnreachableReruns | None = None
    stuck: Callable[[str, str], None] | None = None
    #: The tests the PR's delivery saw fail in its own checks; those skip the rerun (issue #2283).
    local_failures: Callable[[RedRun], Iterable[str]] | None = None
    #: The heads already rerun once, as ``(pr, head)``; the caller shares one set between steps.
    rerun_heads: set[tuple[str, str]] = field(default_factory=set)
    #: Brings a PR red only from main up to date once main no longer fails its tests (issue #3346).
    #: A refresh answering False queued the PR behind older ones; it keeps waiting (issue #4493).
    refresh: Callable[[RedRun], object] | None = None
    #: Holds an issue whose attempts fail the same test the same way twice in a row (issue #3526).
    repeats: RepeatedRed | None = None
    #: What people wrote on the PR and its issue since the last attempt, as brief text (issue #3699).
    #: It is told the red run and the issue's external id, as ``GH-12``.
    comments: Callable[[RedRun, str], str] | None = None
    turns: dict[str, int] = field(default_factory=dict)
    gave_up: set[str] = field(default_factory=set)
    _handled: set[tuple[str, str, str, str]] = field(default_factory=set)
    #: The red runs whose failures were all main's, asked about again until main is fixed.
    _on_main: set[tuple[str, str, str, str]] = field(default_factory=set)
    #: Each red run handed back, answered again on every later look (issue #3516).
    #: PR #3494 is ready, and a look that answered nothing dropped its release before a lane was free.
    _handed: dict[tuple[str, str, str, str], SentBack] = field(default_factory=dict)
    #: Per issue, the tests its last hand-back named, so a repeat is said aloud (issue #5054).
    _last_failed: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def __call__(self, issue: BoardIssue) -> SentBack | None:
        """The hand-back for one issue's red run, or None when there is nothing to do."""
        red = self.source(issue)
        if red is None or red.pr in self.gave_up:
            return None
        key = (red.pr, red.head_sha, red.run_id, red.attempt)
        if key in self._handled:
            return self._handed.get(key)  # the same hand-back, until a lane takes it (issue #3516)
        if self._waits_on_main(red, key):
            return None
        if self.unreachable is not None and unreachable(red.log):
            if self._network(red, self.unreachable) != "wait":
                self._handled.add(key)
            return None
        if self._mains(red):
            self._on_main.add(key)
            return None
        return self._rerun_or_hand_back(red, key, issue.external_id)

    def _rerun_or_hand_back(self, red: RedRun, key: tuple[str, str, str, str], issue: str) -> SentBack | None:
        """Rerun the head once, or hand the red run back and mark it handled.

        A rerun leaves the run unmarked (issue #4529): an aggregate gate's rerun
        moves no run or attempt, so the next look with the same run must reach
        the hand-back instead of being answered None by the handled check.
        """
        if self._reran(red):  # only a burst-limited rerun raises, so the red run is asked again
            return None
        self._handled.add(key)
        return self._hand_back(red, issue)

    def rerun_first(self, issue: BoardIssue) -> bool:
        """Only the rerun that comes before any hand-back, which needs no free lane (issue #3078).

        A head already rerun, a run that never reached GitHub and a failure
        that is main's are all left for the full step.
        """
        red = self.source(issue)
        if red is None or self._rerun_before(red) or unreachable(red.log):
            return False
        return not self._mains(red) and self._reran(red)

    def _rerun_before(self, red: RedRun) -> bool:
        """Whether the head was rerun already, by this process or before a restart (issue #3343).

        The loop restarted at 10:32 on 23 December and forgot PR #3333's rerun,
        so it reran the head a second time instead of handing it back. A run on
        its second attempt or later says on GitHub itself that it was rerun.
        """
        return (red.pr, red.head_sha) in self.rerun_heads or rerun_attempt(red)

    def _waits_on_main(self, red: RedRun, key: tuple[str, str, str, str]) -> bool:
        """Whether a run red from main still waits for main, or was brought up to date (issue #3346).

        On 23 December main went red, and PR #3333 and three others failed with
        it. Each run was judged main's once and never looked at again, so the
        PRs stayed red after main was fixed. Once main no longer fails the
        run's tests, ``refresh`` brings the PR up to date; without one, or when
        it is refused, the run takes the usual path.
        """
        if key not in self._on_main:
            return False
        if self._shared_with_main(red):
            return True
        self._on_main.discard(key)
        if self.refresh is None:
            return False
        try:
            started = self.refresh(red)
        except (RuntimeError, OSError) as error:
            self._trace(REFRESH_FAILED_EVENT, red, reason=f"could not bring the PR up to date: {error}")
            return False
        if started is False:  # queued behind older PRs (issue #4493): asked again next pass
            self._on_main.add(key)
            return True
        self._handled.add(key)
        self._trace(MAIN_FIXED_EVENT, red, reason="main no longer fails these tests; PR brought up to date")
        return True

    def _shared_with_main(self, red: RedRun) -> bool:
        """Whether every test the red run failed also failed on main's latest run, without a trace."""
        tests = failing_tests(red.log)
        if self.main_failures is None or not tests:
            return False
        return bool(known_red(tests, self.main_failures()))

    def _mains(self, red: RedRun) -> bool:
        """Whether every test the red run failed also failed on main's latest run."""
        if not self._shared_with_main(red):
            return False
        names = ", ".join(failing_tests(red.log))
        self._trace(MAIN_FAILURE_EVENT, red, reason=f"main's failure: {names} also failed on main")
        return True

    def _network(self, red: RedRun, reruns: UnreachableReruns) -> str:
        """Rerun a run that never reached GitHub, or name it in Needs you (issue #1677)."""
        decision = reruns.decide(red.pr, red.head_sha)
        if decision == "rerun" and self.rerun is not None:
            self.rerun(red)
            self._trace(UNREACHABLE_RERUN_EVENT, red, reruns=reruns.record(red.pr, red.head_sha))
        elif decision == "stuck":
            self._trace(UNREACHABLE_EVENT, red, reason=NEEDS_YOU)
            if self.stuck is not None:
                self.stuck(red.pr, stuck_comment(red.check, red.pr))
        return decision

    def _reran(self, red: RedRun) -> bool:
        """Rerun a head's failed jobs the first time it is red; say whether it was rerun now."""
        if self.rerun is None:
            return False
        head = (red.pr, red.head_sha)
        if self._rerun_before(red):
            self._trace(FAILED_AGAIN_EVENT, red)
            return False
        if self._failed_locally(red):
            return False
        try:
            self.rerun(red)
        except (OSError, RuntimeError, ValueError) as error:
            if not permission_refused(error):
                raise  # a burst limit or a lost connection: the red run is asked about again
            self._trace(RERUN_REFUSED_EVENT, red, reason=f"GitHub refused the rerun: {error}")
            return False
        self.rerun_heads.add(head)
        self._trace(RERUN_EVENT, red)
        return True

    def _failed_locally(self, red: RedRun) -> bool:
        """Whether the delivery's own checks already failed every test this run failed (issue #2283)."""
        if self.local_failures is None:
            return False
        if not already_failed_locally(failing_tests(red.log), self.local_failures(red)):
            return False
        self._trace(
            RERUN_SKIPPED_EVENT, red, reason="these tests already failed in the delivery's own checks"
        )
        return True

    def _repeated(self, red: RedRun, issue: str) -> bool:
        """Whether this red attempt failed as the last one did, so the issue is now held (issue #3526)."""
        if self.repeats is None:
            return False
        log = _COLOUR.sub("", red.log)
        if not self.repeats.held_again(issue, red.pr, signature(failing_tests(log), log)):
            return False
        self.gave_up.add(red.pr)
        self._trace(REPEAT_HELD_EVENT, red, issue=issue, reason="the same tests failed the same way twice")
        return True

    def _repeat_note(self, red: RedRun, issue: str) -> str:
        """Name the tests that failed on this issue's last hand-back too (issue #5054)."""
        tests = failing_tests(red.log)
        before = self._last_failed.get(issue, ())
        self._last_failed[issue] = tests
        return repeat_note([test for test in tests if test in before], failure_messages(red.log))

    def _trace(self, event: str, red: RedRun, **extra: object) -> None:
        if self.emit is not None:
            self.emit(event, {**_red_payload(red), **extra})

    def _hand_back(self, red: RedRun, issue: str) -> SentBack | None:
        if self._repeated(red, issue):
            return None
        done = self.turns.get(red.pr, 0)
        if done < MAX_TURNS:
            self.turns[red.pr] = done + 1
            turn = f"turn {done + 1} of {MAX_TURNS}"
            lead = f"PR #{red.pr} failed the check {red.check} in CI ({turn}). Its log ends:"
            written = self.comments(red, issue) if self.comments is not None else ""
            note = self._repeat_note(red, issue)
            sent = _sent(red, CI_EVENT, lead, "\n\n".join(part for part in (note, written) if part))
            if unnamed(red.log):
                self._trace(UNNAMED_EVENT, red, reason="the log has a FAILED line but no test was named")
            self._handed[(red.pr, red.head_sha, red.run_id, red.attempt)] = sent
            return sent
        self.gave_up.add(red.pr)
        self.give_up(red)
        if self.released is not None:
            self.released(issue, red.pr, failing_tests(red.log))
        lead = (
            f"PR #{red.pr} still failed the check {red.check} after {MAX_TURNS} turns, so it is now partial."
        )
        return _sent(red, GAVE_UP_EVENT, lead)


def review_or_ci(
    review: Callable[[BoardIssue], SentBack | None], ci: Callable[[BoardIssue], SentBack | None]
) -> Callable[[BoardIssue], SentBack | None]:
    """One source for the review retry: a review sent back first, else a red CI run."""

    def source(issue: BoardIssue) -> SentBack | None:
        return review(issue) or ci(issue)

    return source


def holding_red_drafts(
    fetch: Callable[[], list[BoardIssue]], held: Callable[[], Iterable[str]]
) -> Callable[[], list[BoardIssue]]:
    """The loop's board with each issue whose kept draft went red marked as held by it (issue #1485).

    The red look rewrites a kept draft's body without its closing line, and a
    draft labelled only ``partial`` holds nothing by its branch, so the issue
    lost its open pull request and the step above never asked about it. On
    18 December four such drafts sat red for an hour.
    """

    def _fetch() -> list[BoardIssue]:
        numbers = set(held())
        return [
            replace(issue, has_open_pr=True) if issue.external_id.removeprefix("GH-") in numbers else issue
            for issue in fetch()
        ]

    return _fetch


#: The event written when a held draft that is no longer open leaves the register (issue #1545).
DROPPED_EVENT = "ci.handback_dropped"


def dropping_closed_drafts(
    held: Callable[[], Mapping[str, str]],
    open_prs: Callable[[], Iterable[str]],
    release: Callable[[str], None],
    emit: Callable[[str, dict[str, object]], None],
) -> Callable[[], frozenset[str]]:
    """The held issues, after letting go of each one whose draft is closed or merged (issue #1545).

    ``held`` maps each held issue to its pull request, and ``open_prs``
    answers the numbers of the open pull requests. On 18 December the
    supervisor closed the red draft PR #1496, and the loop still skipped its
    issue #1440 for hours. A failed read of the open pull requests keeps
    every entry until the next look.
    """

    def _held() -> frozenset[str]:
        entries = {str(issue): str(pr) for issue, pr in held().items()}
        if not entries:
            return frozenset()
        try:
            still_open = {str(number) for number in open_prs()}
        except RuntimeError, OSError:
            return frozenset(entries)
        for issue, pr in entries.items():
            if pr in still_open:
                continue
            release(pr)
            reason = f"PR #{pr} is closed or merged, so issue #{issue} no longer waits for it"
            emit(DROPPED_EVENT, {"pr": pr, "issue": issue, "reason": reason})
        return frozenset(issue for issue, pr in entries.items() if pr in still_open)

    return _held


def releasing(give_up: Callable[[RedRun], None], release: Callable[[str], None]) -> Callable[[RedRun], None]:
    """A give-up that also lets the issue go, so a fresh attempt may pick it (issue #1485)."""

    def _give_up(red: RedRun) -> None:
        give_up(red)
        release(red.pr)

    return _give_up


#: Events that start a continuation of an open pull request (issue #1377).
CONTINUATION_EVENTS = frozenset({"delivery.continued", CI_EVENT})

#: The event that ends any attempt, a continuation included.
FINISHED_EVENT = "delivery.finished"


@dataclass(frozen=True)
class Continuation:
    """A hand-back continuation still running: its attempt and when it began."""

    attempt: int
    started_at: str


def running_continuation(events: Iterable[tuple[str, int | None, str]]) -> Continuation | None:
    """The continuation one issue's events say is running, or None.

    ``events`` are ``(event_type, attempt, occurred_at)`` oldest first. A
    continuation runs when its start came after the issue's last finish, so
    ``dev-org stop <issue>`` can reach it as it reaches a first attempt.
    """
    running: Continuation | None = None
    for event_type, attempt, occurred_at in events:
        if event_type in CONTINUATION_EVENTS:
            running = Continuation(attempt=attempt or 1, started_at=occurred_at)
        elif event_type == FINISHED_EVENT:
            running = None
    return running


#: The event a continuation writes when it stops because its issue is already done (issue #1409).
DONE_ELSEWHERE_EVENT = "delivery.stopped_after_merge"


def merged_pr(issue: Mapping[str, object], pull_request: Mapping[str, object] | None) -> str | None:
    """The merged PR that already delivered an issue, or ``""`` for a closed issue without one.

    None means the issue is still open with no merged PR, so a new PR may open.
    """
    if pull_request and str(pull_request.get("state") or "") == "merged":
        return str(pull_request.get("number") or "")
    return "" if str(issue.get("state") or "").lower() == "closed" else None


def _issue_or_open(gateway: object, external_id: str) -> Mapping[str, object]:
    """The issue's fields, or none at all (an open issue) when the board cannot be read."""
    try:
        return gateway.read_issue(external_id)  # type: ignore[attr-defined,no-any-return]
    except RuntimeError, OSError, ValueError, TimeoutError:
        return {}


def stop_after_merge(
    gateway: object, external_id: str, *, emit: Callable[[dict[str, object]], None], error: type[Exception]
) -> None:
    """Raise ``error`` before a PR opens when the issue's PR merged or the issue closed (issue #1409).

    The branch was pushed before this check, so the work stays on it as
    ``dev-org stop`` keeps it. The stop goes to the trace with the merged PR.
    An issue that cannot be read is taken as open, so the work still reaches
    its pull request (issue #5816); the merged pull request is still looked up.
    """
    issue = _issue_or_open(gateway, external_id)
    find = getattr(getattr(gateway, "git", None), "pull_request_v1", None)
    try:
        pull_request = find(external_id) if callable(find) else None
    except RuntimeError:
        pull_request = None
    pr = merged_pr(issue, pull_request)
    if pr is None:
        return
    reason = f"PR #{pr} has merged" if pr else "the issue is closed"
    emit(
        {
            "event_type": DONE_ELSEWHERE_EVENT,
            "external_id": external_id,
            "source": "dev-org",
            "payload": {"issue": external_id, "pr": int(pr) if pr.isdigit() else None, "reason": reason},
        }
    )
    message = f"no new PR for issue #{external_id}: {reason}; the work stays on its branch"
    raise error(message)


def _red_payload(red: RedRun) -> dict[str, object]:
    return {
        "pr": red.pr,
        "check": red.check,
        "head_sha": red.head_sha,
        "run_id": red.run_id,
        "attempt": red.attempt,
        "tests": list(failing_tests(red.log)),
        "messages": failure_messages(red.log),
    }


def _brief(log: str) -> str:
    """The failed tests, then the log's tail, whose last lines may hold only teardown (issue #3483)."""
    tail = log_tail(log)
    if not tail:
        return "(GitHub gave no log for this job.)"
    clean = _COLOUR.sub("", log)
    tests = failure_lines(failing_tests(clean), clean)  # with each test's assertion text (issue #3526)
    named = f"Failed tests:\n{tests}\n" if tests else ""
    return f"{named}```\n{tail}\n```"


def _sent(red: RedRun, event: str, lead: str, written: str = "") -> SentBack:
    body = _brief(red.log)
    review = Review(
        state="CI_FAILED",
        submitted_at="",
        body=f"{body}\n\n{written}" if written else body,
        author=red.check,
        review_id=f"ci-{red.head_sha}-{red.run_id}",
    )
    return SentBack(pr=red.pr, review=review, event=event, heading=CI_HEADING, lead=lead)


#: The names other modules take from here; the value types now live in the core's common layer.
__all__ = [
    "CI_EVENT",
    "CI_HEADING",
    "CONTINUATION_EVENTS",
    "DONE_ELSEWHERE_EVENT",
    "DROPPED_EVENT",
    "FAILED_AGAIN_EVENT",
    "FINISHED_EVENT",
    "GAVE_UP_EVENT",
    "MAIN_FAILURE_EVENT",
    "MAIN_FIXED_EVENT",
    "MAX_TURNS",
    "REFRESH_FAILED_EVENT",
    "RERUN_EVENT",
    "RERUN_HEADS",
    "TAIL_LINES",
    "UNNAMED_EVENT",
    "CiHandback",
    "Continuation",
    "RedRun",
    "dropping_closed_drafts",
    "failed_tests_in",
    "failing_tests",
    "failure_messages",
    "give_up_comment",
    "holding_red_drafts",
    "log_tail",
    "main_failures_from",
    "merged_pr",
    "red_run",
    "releasing",
    "rerun_attempt",
    "review_or_ci",
    "running_continuation",
    "stop_after_merge",
    "unnamed",
]
