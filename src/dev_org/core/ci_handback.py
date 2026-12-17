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
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.review_retry import Review, SentBack

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from dev_org.core.board import BoardIssue

#: The heading the failed job's log is put under in the engine's brief.
CI_HEADING = "## CI failure to fix"

#: The event each hand-back writes, and the one the give-up writes.
CI_EVENT = "ci.handback"
GAVE_UP_EVENT = "ci.handback_gave_up"

#: How many turns one pull request gets for its red runs.
MAX_TURNS = 2

#: How many lines of the failed job's log the engine reads.
TAIL_LINES = 80

_COLOUR = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


@dataclass(frozen=True)
class RedRun:
    """One failed required check on a pull request's current head."""

    pr: str
    check: str
    run_id: str
    head_sha: str
    log: str = ""


def log_tail(log: str, lines: int = TAIL_LINES) -> str:
    """The last ``lines`` lines of a job log, with terminal colour codes removed."""
    return "\n".join(_COLOUR.sub("", log).splitlines()[-lines:])


def red_run(
    *, pr: str, head_sha: str, jobs: Iterable[Mapping[str, object]], in_progress: bool
) -> RedRun | None:
    """The first failed job on the PR's current head, or None.

    A run still in progress may yet turn green or be replaced, and a failed
    job on an older commit was answered by the newer push, so both give None.
    """
    if in_progress or not head_sha:
        return None
    for job in jobs:
        if str(job.get("head_sha") or "") == head_sha:
            return RedRun(
                pr=pr,
                check=str(job.get("name") or ""),
                run_id=str(job.get("run_id") or job.get("job_id") or ""),
                head_sha=head_sha,
                log=str(job.get("log") or ""),
            )
    return None


@dataclass
class CiHandback:
    """The loop's red-CI step, asked once per issue as the review retry asks.

    ``source`` answers an issue's red run or None; ``give_up`` marks the PR
    ``partial`` and comments on it once its turns are spent. ``turns`` counts
    the hand-backs per PR; each red run (its PR, head and run) is handled once.
    """

    source: Callable[[BoardIssue], RedRun | None]
    give_up: Callable[[RedRun], None]
    turns: dict[str, int] = field(default_factory=dict)
    gave_up: set[str] = field(default_factory=set)
    _handled: set[tuple[str, str, str]] = field(default_factory=set)

    def __call__(self, issue: BoardIssue) -> SentBack | None:
        """The hand-back for one issue's red run, or None when there is nothing to do."""
        red = self.source(issue)
        if red is None or red.pr in self.gave_up:
            return None
        key = (red.pr, red.head_sha, red.run_id)
        if key in self._handled:
            return None
        self._handled.add(key)
        done = self.turns.get(red.pr, 0)
        if done < MAX_TURNS:
            self.turns[red.pr] = done + 1
            turn = f"turn {done + 1} of {MAX_TURNS}"
            lead = f"PR #{red.pr} failed the check {red.check} in CI ({turn}). Its log ends:"
            return _sent(red, CI_EVENT, lead)
        self.gave_up.add(red.pr)
        self.give_up(red)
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


def give_up_comment(red: RedRun) -> str:
    """The comment a PR gets when its CI turns are spent."""
    return (
        f"The required check `{red.check}` still fails on {red.head_sha[:12]} after "
        f"{MAX_TURNS} turns handed back to the engine. This pull request is now `partial`, "
        "and its issue may be picked again."
    )


def _sent(red: RedRun, event: str, lead: str) -> SentBack:
    tail = log_tail(red.log)
    review = Review(
        state="CI_FAILED",
        submitted_at="",
        body=f"```\n{tail}\n```" if tail else "(GitHub gave no log for this job.)",
        author=red.check,
        review_id=f"ci-{red.head_sha}-{red.run_id}",
    )
    return SentBack(pr=red.pr, review=review, event=event, heading=CI_HEADING, lead=lead)
