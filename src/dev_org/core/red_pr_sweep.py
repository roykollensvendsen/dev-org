"""Hold every red delivery pull request for the CI hand-back, even after a restart (issue #1493).

Issue #1485 handed a red draft back to its engine only when the loop that
knew the draft saw it turn red. The loop restarts on every merged code
change, so a draft red at that moment was never handed back: on 18 December
PR #1474 and PR #1476 sat red until the supervisor closed them.

The sweep runs on start and then once an hour. A source callable (wired by
the caller over its gateway, ADR-DEV-012) answers the open delivery pull
requests whose CI on the current head is red with nothing running, as
``(issue, pr)`` pairs. Each one not already held is held in the register, so
the loop's red-CI step (``core.ci_handback``) asks about it: one rerun
first, then the log tail to the engine, then ``partial``.

A pull request red only from main (issue #1816) is not the engine's fault: on
19 December PR #1800 was rebased onto a red main and failed with main's own
errors. Two optional callables, wired by the caller like ``release``, let
the sweep ask whether every failure is main's and, if so, bring the pull
request up to date instead of handing it back.

A stall the watch opens for a red ready pull request makes the sweep look at
once instead of waiting out its hour (issue #2645). The caller wires the open
stalls in as a callable; each open stall causes one early look.

On 22 December PR #3067 sat red for 20 minutes while every lane was busy: the
rerun that starts a hand-back was asked for only when a lane came free (issue
#3078). The caller therefore also names each pull request the watch has just
seen red, and the sweep asks for that first rerun itself.

PR #3390 went back to its engine at 17.40 UTC on 23 December and no rework
came; its open PR kept issue #3307 from being picked for 13 hours (issue
#3625). A PR handed back with no new commit for ``RELIEVE_AFTER_S`` is closed
by the ``relieve`` callable, with its branch kept, and ``flow.relieved`` says so.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from dev_org.core.ci_handback import FAILED_AGAIN_EVENT, RERUN_EVENT
from dev_org.core.ready_on_ci_round import WAITING, WaitingDrafts
from dev_org.core.red_runs import failed_tests, partial_release_comment, relief_comment

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: The event the sweep writes for each red pull request it holds.
SWEPT_EVENT = "ci.red_swept"
SWEEP_FAILED_EVENT = "ci.red_sweep_failed"
#: The event the sweep writes for a red pull request whose failures were all main's.
FROM_MAIN_EVENT = "ci.red_from_main"
PARTIAL_RELEASED_EVENT = "ci.red_partial_released"
#: The event of a handed-back PR closed because no rework came (issue #3625).
RELIEVED_EVENT = "flow.relieved"
RELIEF_RULE = "handed-back-no-rework"
#: How long a handed-back PR waits for a new commit before it is closed, in seconds.
RELIEVE_AFTER_S = 7200.0

#: How often the sweep looks, in seconds, after its first look on start.
EVERY_S = 3600.0

#: The stall rules that make the sweep look early, as the stall watch names them.
STALL_RULES = frozenset({"red-ready-pr", "red-not-handed-back"})

#: What the merge pass says about a red pull request, before and after its rerun.
WAITING_RERUN = "red CI, waiting for its rerun"
HANDED_BACK = "red CI, handed back"
#: What it says when the head's rerun already failed again and waits to go back (issue #3449).
FAILED_AGAIN = "red CI, failed again after its rerun; waits to go back to its engine"

#: What the merge pass said before, and still says about a draft that is not red.
LEFT_FOR_DELIVERY = "the draft advanced inside the stale bound and is left for its delivery"


@dataclass
class RedPrSweep:
    """The loop's look at every red delivery pull request, on start and then every ``every_s``."""

    source: Callable[[], Iterable[tuple[str, str]]]
    emit: Callable[[str, dict[str, object]], None]
    register: WaitingDrafts = WAITING
    every_s: float = EVERY_S
    clock: Callable[[], float] = time.monotonic
    #: Closes each red ``partial`` PR whose issue is ready, answering ``(issue, pr)`` (issue #1504).
    release: Callable[[], Iterable[tuple[str, str]]] | None = None
    #: Answers whether every failure of a red PR is also main's, given ``(issue, pr)`` (issue #1816).
    from_main: Callable[[str, str], bool] | None = None
    #: Brings a red PR up to date with main, given ``(issue, pr)`` (issue #1816).
    update: Callable[[str, str], None] | None = None
    #: Asks for a newly held PR's first rerun, given its issue, so it waits for no lane (issue #3078).
    rerun: Callable[[str], object] | None = None
    #: Answers the stalls to look at early, each with its ``rule`` and ``subject`` (issue #2645).
    stalls: Callable[[], Iterable[Mapping[str, object]]] | None = None
    #: Closes a handed-back PR still on ``head``, given ``(issue, pr, head, waited_s)``,
    #: answering whether it did; a False means a new commit landed (issue #3625).
    relieve: Callable[[str, str, str, float], bool] | None = None
    relieve_after_s: float = RELIEVE_AFTER_S
    wall: Callable[[], float] = time.time
    _last: float | None = field(default=None, init=False)
    #: The red stalls the last call saw, by rule and subject, so each causes a single early look.
    _seen: frozenset[tuple[str, str]] = field(default=frozenset(), init=False)

    def __call__(self) -> list[tuple[str, str]]:
        """Hold each red pull request not held yet; answer the ones held now."""
        self._relieve_stale()
        now = self.clock()
        stalled = self._newly_stalled()
        if self._last is not None and now - self._last < self.every_s and not stalled:
            return []
        self._last = now
        held_now: list[tuple[str, str]] = []
        held = self.register.handback_issues()
        try:
            red = list(self.source())
        except (RuntimeError, OSError) as error:  # a missing key or a down GitHub waits for the next look
            self.emit(SWEEP_FAILED_EVENT, {"reason": str(error)})
            return []
        for issue, pr in red:
            if str(issue) in held:
                self._red_again(str(issue), str(pr), stalled)
                continue
            if self._updated_from_main(str(issue), str(pr)):
                continue
            self.register.hold_for_handback(str(issue), str(pr))
            self.emit(SWEPT_EVENT, {"issue": str(issue), "pr": str(pr)})
            held_now.append((str(issue), str(pr)))
            self._note(str(pr), asked=self._ask_rerun(str(issue), str(pr)), otherwise=WAITING_RERUN)
        self._release_partials()
        return held_now

    def _relieve_stale(self) -> None:
        """Close each held PR handed back longer than ``relieve_after_s`` ago (issue #3625).

        It reads only the register, so it runs on every call, not once an hour.
        """
        if self.relieve is None:
            return
        for issue, pr in self.register.handback_held().items():
            waited = handed_back_for(pr, self.wall(), self.register)
            if waited is not None and waited >= self.relieve_after_s:
                self._relieve(self.relieve, (issue, pr), waited)

    def _relieve(
        self, relieve: Callable[[str, str, str, float], bool], pair: tuple[str, str], waited: float
    ) -> None:
        """Close one stale handed-back PR, or forget its wait when a new commit landed."""
        issue, pr = pair
        try:
            closed = relieve(issue, pr, self.register.red_note(_head_key(pr)), waited)
        except (RuntimeError, OSError) as error:
            self.emit(SWEEP_FAILED_EVENT, {"reason": str(error), "pr": pr})
            return
        self.register.note_red(_handed_at_key(pr), "")
        if not closed:
            return
        self.register.release_handback(pr)
        payload: dict[str, object] = {"rule": RELIEF_RULE, "pr": pr, "issue": issue}
        self.emit(RELIEVED_EVENT, payload | {"waited_s": round(waited), "branch_kept": True})

    def _note(self, pr: str, *, asked: bool, otherwise: str) -> None:
        """Note what the merge pass says about a red PR; a hand-back stays noted unless a rerun was asked.

        PR #3494 went back to its engine at 17:40 UTC on 23 December, and its
        issue was not held, so the sweep held it at 17:49 and noted it as waiting
        for a rerun nobody asked. The watch then called it red and not handed
        back for 21 minutes (issue #3501).
        """
        if asked:
            self.register.note_red(pr, WAITING_RERUN)
        elif self.register.red_note(pr) != HANDED_BACK:
            self.register.note_red(pr, otherwise)

    def _newly_stalled(self) -> frozenset[str]:
        """The PRs of red stalls opened since the last call; a closed one is forgotten (issue #2645)."""
        if self.stalls is None:
            return frozenset()
        named = [(str(stall["rule"]), str(stall["subject"])) for stall in self.stalls()]
        opened = frozenset(stall for stall in named if stall[0] in STALL_RULES)
        fresh = opened - self._seen
        self._seen = opened
        return frozenset(subject.removeprefix("PR #") for _rule, subject in fresh)

    def _red_again(self, issue: str, pr: str, stalled: frozenset[str]) -> None:
        """Ask the rerun for a held PR the watch has just named red again (issue #3429).

        PR #3390 was held at 12:10 on 23 December, went green, and turned red on
        a new head at 13:15. Its issue was still held, so the sweep passed it by
        and the rerun waited for a free lane. A head already rerun is not rerun.

        On 23 December PR #3398's head had been rerun three times and failed each
        time, so no rerun was asked, yet the merge pass kept saying it waited for
        one (issue #3449). Only a rerun really asked for is noted so.

        On 23 December PR #3390 had already gone back to its engine when
        red-ready-pr stalled at 17.55 UTC, and this look rewrote its note to
        "waits to go back" (issue #3498). A hand-back stays noted.
        """
        if pr not in stalled:
            return
        self._note(pr, asked=self._ask_rerun(issue, pr), otherwise=FAILED_AGAIN)

    def _ask_rerun(self, issue: str, pr: str) -> bool:
        """Ask for the PR's first rerun now, answering whether one was asked (issue #3078).

        A refused one is left for the loop's own step.
        """
        if self.rerun is None:
            return False
        try:
            return bool(self.rerun(issue))
        except (RuntimeError, OSError, ValueError) as error:
            self.emit(SWEEP_FAILED_EVENT, {"reason": str(error), "pr": pr})
            return False

    def _updated_from_main(self, issue: str, pr: str) -> bool:
        """Bring a PR red only from main up to date, answering whether it was (issue #1816)."""
        if self.from_main is None or self.update is None:
            return False
        try:
            if not self.from_main(issue, pr):
                return False
            self.update(issue, pr)
        except (RuntimeError, OSError) as error:  # an unknown answer hands the PR back as before
            self.emit(SWEEP_FAILED_EVENT, {"reason": str(error), "pr": pr})
            return False
        self.emit(FROM_MAIN_EVENT, {"issue": issue, "pr": pr})
        return True

    def _release_partials(self) -> None:
        """Close each red ``partial`` PR so its issue is free for a fresh pick (issue #1504)."""
        if self.release is None:
            return
        try:
            released = list(self.release())
        except (RuntimeError, OSError) as error:
            self.emit(SWEEP_FAILED_EVENT, {"reason": str(error)})
            return
        for issue, pr in released:
            self.emit(PARTIAL_RELEASED_EVENT, {"issue": str(issue), "pr": str(pr)})


def noting(
    emit: Callable[[str, dict[str, object]], None],
    register: WaitingDrafts = WAITING,
    wall: Callable[[], float] = time.time,
) -> Callable[[str, dict[str, object]], None]:
    """The red-CI step's trace, also noting where each red pull request stands for the merge pass.

    The first hand-back on a head also notes when it went back (issue #3625).
    """

    def _emit(event: str, payload: dict[str, object]) -> None:
        pr = str(payload.get("pr") or "")
        if pr and event == RERUN_EVENT:
            register.note_red(pr, WAITING_RERUN)
        elif pr and event == FAILED_AGAIN_EVENT:
            _note_handed_back(pr, str(payload.get("head_sha") or ""), register, wall())
        emit(event, payload)

    return _emit


def _head_key(pr: str) -> str:
    """The note that keeps the head a pull request was handed back on."""
    return f"{pr}@head"


def _handed_at_key(pr: str) -> str:
    """The note that keeps when a pull request was first handed back on its head (issue #3625)."""
    return f"{pr}@handed_at"


def _note_handed_back(pr: str, head: str, register: WaitingDrafts, now: float) -> None:
    """Note ``pr`` handed back on ``head``; the time is kept from the first hand-back on that head."""
    again = register.red_note(_head_key(pr)) == head and register.red_note(_handed_at_key(pr))
    if not again:
        register.note_red(_handed_at_key(pr), str(now))
    register.note_red(pr, HANDED_BACK)
    register.note_red(_head_key(pr), head)


def handed_back_for(pr: str, now: float, register: WaitingDrafts = WAITING) -> float | None:
    """How long ``pr`` has waited since it was handed back, or None when it waits for no rework."""
    if register.red_note(pr) != HANDED_BACK:
        return None
    try:
        return now - float(register.red_note(_handed_at_key(pr)))
    except ValueError:
        return None


def handed_back(pr: str, head: str, register: WaitingDrafts = WAITING) -> bool:
    """Whether ``pr``'s red CI on ``head`` already went back to its engine (issue #3450).

    PR #3427 was handed back at 14:16 on 23 December, but every lane was busy
    until 14:39, so the stall watch called it red and not handed back. A new
    head starts afresh: its red CI has not gone back yet.

    PR #3447 was handed back at 16:19 by a loop older than that head note, so
    the restarted watch called it stalled at 16:37 (issue #3482). A hand-back
    noted without a head counts for the head it finds; a new red head gets its
    rerun first, and that rewrites the note.
    """
    kept = register.red_note(_head_key(pr))
    noted = register.red_note(pr) == HANDED_BACK
    return noted and bool(head) and kept in {head, ""}


class ReliefCloser(Protocol):
    """What closing a handed-back PR with no rework needs of the board (issue #3625)."""

    def pr_head(self, *, pr: str) -> dict[str, object]:
        """Whether the PR is open (``state``), and its ``head`` commit."""
        ...

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        """The failed jobs on the PR's head, with their log tail."""
        ...

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Change an issue's or pull request's fields, such as its state."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Comment on an issue or pull request."""
        ...


def relief_on(board: Callable[[], ReliefCloser]) -> Callable[[str, str, str, float], bool]:
    """Close a handed-back PR still open on its handed-back head, keeping its branch (issue #3625).

    The failing tests and their messages go on the PR and on its issue. A PR
    with a new head, or no longer open, is left alone and answers False.
    """

    def relieve(issue: str, pr: str, head: str, waited_s: float) -> bool:
        github = board()
        now = github.pr_head(pr=pr)
        if now.get("state") != "open" or (head and now.get("head") != head):
            return False
        logs = "\n".join(str(job.get("log") or "") for job in github.failed_check_jobs(pr=pr))
        comment = relief_comment(pr, waited_s, failed_tests(logs))
        github.add_issue_comment(pr, comment)
        github.update_issue(pr, {"state": "closed"})
        github.add_issue_comment(issue, comment)
        return True

    return relieve


def left_reason(pr: str, register: WaitingDrafts = WAITING) -> str:
    """The merge pass's reason for leaving a draft that advanced inside the stale bound."""
    return register.red_note(pr) or LEFT_FOR_DELIVERY


__all__ = [
    "FAILED_AGAIN",
    "FROM_MAIN_EVENT",
    "HANDED_BACK",
    "PARTIAL_RELEASED_EVENT",
    "RELIEVED_EVENT",
    "RELIEVE_AFTER_S",
    "SWEPT_EVENT",
    "WAITING_RERUN",
    "RedPrSweep",
    "ReliefCloser",
    "handed_back",
    "handed_back_for",
    "left_reason",
    "noting",
    "partial_release_comment",
    "relief_on",
]
