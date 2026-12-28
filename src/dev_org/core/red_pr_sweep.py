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

On 24 December PR #3616 stayed red and ready for 34 minutes (issue #3676).
The sweep now remembers when it first saw each pull request red, looks again
once that passes the limit, and turns one still red into a draft.

On 25 December PR #4276 stayed red and ready for 55 minutes (issue #4390):
twelve merges restarted the loop, each under 11 minutes apart, and every
restart forgot when the PR turned red. That moment is now kept in the
register, on the wall clock, so it survives a restart.

On 26 December the sweep drafted PR #4518 at 00.28 UTC; its engine pushed a
new head and made it ready, and that head was red again from 01.10 for 36
minutes (issue #4574). The sweep still counted the PR as drafted, so a draft
now belongs to the head it was made on.

On 27 December PR #5163 was red and ready for 31 minutes (issue #4574 again):
the caller skipped the sweep's draft while a rerun ran, and the sweep counted
it drafted. A draft the caller skipped is now asked for again.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.branches import is_own_branch
from dev_org.core.ci_handback import FAILED_AGAIN_EVENT, RERUN_EVENT
from dev_org.core.labels import NEEDS_HUMAN_LABEL
from dev_org.core.ready_on_ci_round import WAITING, WaitingDrafts
from dev_org.core.red_runs import partial_release_comment

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: The event the sweep writes for each red pull request it holds.
SWEPT_EVENT = "ci.red_swept"
SWEEP_FAILED_EVENT = "ci.red_sweep_failed"
#: The event the sweep writes for a red pull request whose failures were all main's.
FROM_MAIN_EVENT = "ci.red_from_main"
PARTIAL_RELEASED_EVENT = "ci.red_partial_released"
#: The event the sweep writes for a pull request it drafted, red past the limit (issue #3676).
DRAFTED_EVENT = "ci.red_drafted"
#: The event the sweep writes for a red pull request no engine owns, handed to the owner (issue #4418).
TO_OWNER_EVENT = "ci.red_to_owner"
#: The event the sweep writes for a red diagnosis PR handed to a delivery's fix issue (issue #5441).
TO_DELIVERY_EVENT = "ci.red_to_delivery"

#: How long a pull request may stay red before the sweep drafts it, the flow diagnosis's own
#: limit in ``core.flow.merge_stalls``; kept here because the stall package imports this module.
RED_LIMIT_S = 30 * 60
#: The word the kept first red moment carries once the sweep drafted the pull request.
DRAFTED_MARK = "drafted"

#: How long a handed-back red pull request waits for a new commit before it is closed (issue #3625).
RELIEVE_AFTER_S = 2 * 3600
#: The event, and its rule, for a red pull request closed because no rework came (issue #3625).
RELIEVED_EVENT = "flow.relieved"
RELIEF_RULE = "red-pr-not-reworked"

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
    #: The wall clock, since the first red moment it reads is kept across restarts (issue #4390).
    clock: Callable[[], float] = time.time
    #: Closes each red ``partial`` PR whose issue is ready, answering ``(issue, pr)`` (issue #1504).
    release: Callable[[], Iterable[tuple[str, str]]] | None = None
    #: Answers whether every failure of a red PR is also main's, given ``(issue, pr)`` (issue #1816);
    #: a string answer names the main run it matched, for the trace (issue #3659).
    from_main: Callable[[str, str], bool | str] | None = None
    #: Brings a red PR up to date with main, given ``(issue, pr)`` (issue #1816).
    update: Callable[[str, str], None] | None = None
    #: Asks for a newly held PR's first rerun, given its issue, so it waits for no lane (issue #3078).
    rerun: Callable[[str], object] | None = None
    #: Answers the stalls to look at early, each with its ``rule`` and ``subject`` (issue #2645).
    stalls: Callable[[], Iterable[Mapping[str, object]]] | None = None
    #: Turns a pull request still red past ``limit_s`` into a draft, given its number (issue #3676);
    #: ``False`` says it left the PR as it was, so the sweep asks again (issue #4574).
    draft: Callable[[str], bool | None] | None = None
    limit_s: float = RED_LIMIT_S
    #: Closes a PR handed back with no new commit, given ``(issue, pr, head, waited_s)`` (issue #3625).
    relieve: Callable[[str, str, str, float], bool] | None = None
    relieve_after_s: float = RELIEVE_AFTER_S
    #: Hands each red PR that no engine owns to the owner, answering their numbers (issue #4418).
    to_owner: Callable[[], Iterable[str]] | None = None
    #: Hands each red diagnosis PR to a fix issue, answering ``(issue, pr, head)`` once a head (issue #5441).
    to_delivery: Callable[[], Iterable[tuple[str, str, str]]] | None = None
    _last: float | None = field(default=None, init=False)
    #: When the sweep first saw each pull request red, and the head each one was drafted on.
    _red_since: dict[str, float] = field(default_factory=dict, init=False)
    _drafted: dict[str, str] = field(default_factory=dict, init=False)
    #: The red stalls the last call saw, by rule and subject, so each causes a single early look.
    _seen: frozenset[tuple[str, str]] = field(default=frozenset(), init=False)
    #: When the sweep asked each pull request's rerun, so it looks again once that ends (issue #3975).
    _asked: dict[str, float] = field(default_factory=dict, init=False)

    def __call__(self) -> list[tuple[str, str]]:
        """Hold each red pull request not held yet; answer the ones held now."""
        now = self.clock()
        stalled = self._newly_stalled()
        self._asked = {pr: at for pr, at in self._asked.items() if now - at < self.limit_s}
        if not self._due(now, stalled):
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
            if self._updated_from_main(str(issue), str(pr)):
                self.register.release_handback(str(pr))
                continue
            if str(issue) in held:
                self._red_again(str(issue), str(pr), stalled)
                continue
            self.register.hold_for_handback(str(issue), str(pr))
            self.emit(SWEPT_EVENT, {"issue": str(issue), "pr": str(pr)})
            held_now.append((str(issue), str(pr)))
            self._note(str(pr), asked=self._ask_rerun(str(issue), str(pr)), otherwise=WAITING_RERUN)
        relieved = self._relieve_stuck(red, now)
        self._draft_overdue([str(pr) for _issue, pr in red if str(pr) not in relieved], now)
        self._release_partials()
        self._hand_to_owner()
        self._hand_to_delivery()
        return held_now

    def _due(self, now: float, stalled: frozenset[str]) -> bool:
        """Whether to look now: first call, the hour up, a new stall, a rerun asked, or a red PR overdue."""
        if self._last is None or now - self._last >= self.every_s or stalled:
            return True
        return bool(self._asked) or self._overdue(now) or self._relief_due(now)

    def _relief_due(self, now: float) -> bool:
        """Whether a handed-back PR the sweep saw red has waited past ``relieve_after_s`` (issue #3625)."""
        return self.relieve is not None and any(
            now - _handed_at(self.register, pr) >= self.relieve_after_s for pr in self._red_since
        )

    def _relieve_stuck(self, red: list[tuple[str, str]], now: float) -> set[str]:
        """Close each red PR handed back with no new commit for ``relieve_after_s`` (issue #3625).

        PR #3390 went back to its engine at 17.40 UTC on 23 December and no
        rework came. The merge pass passed it over as red and the pick pass
        skipped issue #3307 for its open PR, so it sat for 13 hours.
        """
        if self.relieve is None:
            return set()
        relieved: set[str] = set()
        for issue, pr in red:
            waited = now - self._handed_stamp(str(pr), now)
            if waited < self.relieve_after_s or not self._closed(str(issue), str(pr), waited):
                continue
            relieved.add(str(pr))
            self.emit(
                RELIEVED_EVENT,
                {"rule": RELIEF_RULE, "pr": str(pr), "issue": str(issue), "waited_s": int(waited)},
            )
        return relieved

    def _handed_stamp(self, pr: str, now: float) -> float:
        """When ``pr`` was first seen handed back on its kept head; ``now`` for one not handed back."""
        if self.register.red_note(pr) != HANDED_BACK:
            self.register.note_red(_handed_key(pr), "")
            return now
        head = self.register.red_note(_head_key(pr))
        kept = self.register.red_note(_handed_key(pr)).split()
        if kept[1:2] == [head] or (not head and len(kept) == 1):
            return _float_or(kept[0], now)
        self.register.note_red(_handed_key(pr), f"{now} {head}".strip())
        return now

    def _closed(self, issue: str, pr: str, waited: float) -> bool:
        """Close ``pr`` through the caller's callable and free its issue; whether it was closed."""
        relieve = self.relieve
        if relieve is None:
            return False
        head = self.register.red_note(_head_key(pr))
        try:
            closed = relieve(issue, pr, head, waited)
        except (RuntimeError, OSError) as error:
            self.emit(SWEEP_FAILED_EVENT, {"reason": str(error), "pr": pr})
            return False
        if closed:
            self.register.release_handback(pr)
            for key in (pr, _handed_key(pr), _since_key(pr), _head_key(pr)):
                self.register.note_red(key, "")
        return closed

    def _overdue(self, now: float) -> bool:
        """Whether a red PR the sweep has not drafted yet passed the limit (issue #3676)."""
        return self.draft is not None and any(
            now - since >= self.limit_s for pr, since in self._red_since.items() if self._draft_awaited(pr)
        )

    def _draft_awaited(self, pr: str) -> bool:
        """Whether ``pr`` waits for a draft: never drafted, or drafted before and its new head failed again.

        A new head still rerunning makes no early look, which would find it running and forget it.
        """
        if pr not in self._drafted:
            return True
        return not self._drafted_now(pr) and self.register.red_note(pr) == HANDED_BACK

    def _drafted_now(self, pr: str) -> bool:
        """Whether the sweep drafted ``pr`` on the head it is red on now (issue #4574)."""
        return pr in self._drafted and self._drafted[pr] == self.register.red_note(_head_key(pr))

    def _draft_overdue(self, red: list[str], now: float) -> None:
        """Draft each PR still red past the limit since the sweep first saw it red (issue #3676).

        A PR no longer red is forgotten, so a later red head starts its own clock.
        """
        for pr in set(self._red_since) - set(red):
            self.register.note_red(_since_key(pr), "")
        self._red_since = {pr: self._since(pr, now) for pr in red}
        self._drafted = {pr: head for pr, head in self._drafted.items() if pr in red}
        if self.draft is None:
            return
        for pr, since in self._red_since.items():
            if self._drafted_now(pr) or now - since < self.limit_s or not self._drafted_by_caller(pr):
                continue
            head = self.register.red_note(_head_key(pr))
            self._drafted[pr] = head
            self.register.note_red(_since_key(pr), f"{since} {DRAFTED_MARK} {head}".strip())
            self.emit(DRAFTED_EVENT, {"pr": pr, "red_s": int(now - since)})

    def _drafted_by_caller(self, pr: str) -> bool:
        """Ask the caller to draft ``pr``; whether it did, so a skipped draft is tried again (issue #4574).

        On 27 December the sweep asked to draft PR #5163 at 13.47 UTC while its
        rerun ran. The caller drafts only a PR red right now, so it left it ready,
        yet the sweep counted it drafted on that head and never asked again.
        A caller that answers nothing counts as having drafted.
        """
        if self.draft is None:
            return False
        try:
            return self.draft(pr) is not False
        except (RuntimeError, OSError) as error:
            self.emit(SWEEP_FAILED_EVENT, {"reason": str(error), "pr": pr})
            return False

    def _since(self, pr: str, now: float) -> float:
        """When ``pr`` was first seen red: this loop's memory first, then the register's."""
        if pr in self._red_since:
            return self._red_since[pr]
        return self._kept_since(pr, now)

    def _kept_since(self, pr: str, now: float) -> float:
        """When ``pr`` was first seen red, as the register keeps it across a restart (issue #4390).

        One not kept yet starts its clock now; one already drafted is not drafted again.
        """
        kept = self.register.red_note(_since_key(pr)).split()
        try:
            since = float(kept[0])
        except IndexError, ValueError:
            self.register.note_red(_since_key(pr), str(now))
            return now
        if kept[1:2] == [DRAFTED_MARK]:
            # a note kept before issue #4574 names no head, and counts for the head kept now
            self._drafted[pr] = kept[2] if kept[2:] else self.register.red_note(_head_key(pr))
        return since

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

        On 24 December the sweep reran PR #3952 at 23:34 UTC. The rerun failed
        at 23:38, but the stall was already seen, so nothing looked again, and
        the watch named it after 23 minutes (issue #3975). A rerun the sweep
        asked brings it back, so the PR is noted as failed again.

        On 25 December the sweep reran PR #4212 at 12:47 UTC and the rerun failed
        at 12:48, but the loop restarted at 12:52 and forgot the rerun it asked;
        the watch named it at 13:09 (issue #4244). The register's note survives.
        """
        asked = self._asked.pop(pr, None) is not None or self.register.red_note(pr) == WAITING_RERUN
        if pr not in stalled and not asked:
            return
        self._note(pr, asked=self._ask_rerun(issue, pr), otherwise=FAILED_AGAIN)

    def _ask_rerun(self, issue: str, pr: str) -> bool:
        """Ask for the PR's first rerun now, answering whether one was asked (issue #3078).

        A refused one is left for the loop's own step.
        """
        if self.rerun is None:
            return False
        try:
            asked = bool(self.rerun(issue))
        except (RuntimeError, OSError, ValueError) as error:
            self.emit(SWEEP_FAILED_EVENT, {"reason": str(error), "pr": pr})
            return False
        if asked:
            self._asked[pr] = self.clock()
        return asked

    def _updated_from_main(self, issue: str, pr: str) -> bool:
        """Bring a PR red only from main up to date, answering whether it was (issue #1816).

        A PR already held is asked too: on 24 December PRs #3616, #3627 and
        #3631 failed with main's error, and after main turned green they sat
        red for an hour (issue #3659). The event names the main run matched.
        """
        if self.from_main is None or self.update is None:
            return False
        try:
            matched = self.from_main(issue, pr)
            if not matched:
                return False
            self.update(issue, pr)
        except (RuntimeError, OSError) as error:  # an unknown answer hands the PR back as before
            self.emit(SWEEP_FAILED_EVENT, {"reason": str(error), "pr": pr})
            return False
        run = {"main_run": matched} if isinstance(matched, str) else {}
        self.emit(FROM_MAIN_EVENT, {"issue": issue, "pr": pr, **run})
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

    def _hand_to_owner(self) -> None:
        """Hand each red PR on a dev-org branch that names no delivery to the owner (issue #4418).

        On 27 December PR #5017, a flow diagnosis's fix, was red from 04.45 UTC.
        Its branch names no issue, so no engine could take it back, and the watch
        called it red and not handed back after 23 minutes.
        """
        if self.to_owner is None:
            return
        try:
            handed = list(self.to_owner())
        except (RuntimeError, OSError) as error:
            self.emit(SWEEP_FAILED_EVENT, {"reason": str(error)})
            return
        for pr in handed:
            self.emit(TO_OWNER_EVENT, {"pr": str(pr)})

    def _hand_to_delivery(self) -> None:
        """Hand each red diagnosis PR to a delivery's fix issue, journaled once per red head (issue #5441).

        On 28 December PR #5344 failed only on a newer lint rule of main; a
        technical fault like that is a delivery's work, never the owner's.
        """
        if self.to_delivery is None:
            return
        try:
            handed = list(self.to_delivery())
        except (RuntimeError, OSError) as error:
            self.emit(SWEEP_FAILED_EVENT, {"reason": str(error)})
            return
        for issue, pr, head in handed:
            # noted as handed back on this head, so the stall watch waits for the delivery
            self.register.note_red(str(pr), HANDED_BACK)
            self.register.note_red(_head_key(str(pr)), str(head))
            self.emit(TO_DELIVERY_EVENT, {"issue": str(issue), "pr": str(pr), "head_sha": str(head)})


def noting(
    emit: Callable[[str, dict[str, object]], None],
    register: WaitingDrafts = WAITING,
    clock: Callable[[], float] = time.time,
) -> Callable[[str, dict[str, object]], None]:
    """The red-CI step's trace, also noting where each red pull request stands for the merge pass.

    A rerun also keeps its head and the wall-clock moment it was asked (issue #4418).
    """

    def _emit(event: str, payload: dict[str, object]) -> None:
        pr = str(payload.get("pr") or "")
        notes = {RERUN_EVENT: WAITING_RERUN, FAILED_AGAIN_EVENT: HANDED_BACK}
        if pr and event in notes:
            # the head rerun is kept too, so its failed-again note covers that head alone (issue #3975)
            register.note_red(pr, notes[event])
            register.note_red(_head_key(pr), str(payload.get("head_sha") or ""))
        if pr and event == RERUN_EVENT:  # the head a rerun was really asked on, and when (issue #4418)
            register.note_red(_rerun_key(pr), f"{payload.get('head_sha') or '-'} {clock()}")
        emit(event, payload)

    return _emit


def _since_key(pr: str) -> str:
    """The note that keeps when the sweep first saw a pull request red (issue #4390)."""
    return f"{pr}@red_since"


def _handed_key(pr: str) -> str:
    """The note that keeps when the sweep first saw a pull request handed back, and its head (issue #3625)."""
    return f"{pr}@handed_back"


def _handed_at(register: WaitingDrafts, pr: str) -> float:
    """When ``pr`` was first seen handed back, as kept; infinitely late when it was not."""
    kept = register.red_note(_handed_key(pr)).split()
    return _float_or(kept[0], float("inf")) if kept else float("inf")


def _float_or(text: str, default: float) -> float:
    """``text`` as a number, or ``default`` when it is not one."""
    try:
        return float(text)
    except ValueError:
        return default


def _head_key(pr: str) -> str:
    """The note that keeps the head a pull request was handed back on."""
    return f"{pr}@head"


def handed_back(pr: str, head: str, register: WaitingDrafts = WAITING) -> bool:
    """Whether ``pr``'s red CI on ``head`` already went back to its engine (issue #3450).

    PR #3427 was handed back at 14:16 on 23 December, but every lane was busy
    until 14:39, so the stall watch called it red and not handed back. A new
    head starts afresh: its red CI has not gone back yet.

    PR #3447 was handed back at 16:19 by a loop older than that head note, so
    the restarted watch called it stalled at 16:37 (issue #3482). A hand-back
    noted without a head counts for the head it finds; a new red head gets its
    rerun first, and that rewrites the note.

    A head whose one rerun failed again has nothing left but the hand-back,
    which waits for a lane like PR #3427's did (issue #3975), so it counts too.
    """
    kept = register.red_note(_head_key(pr))
    noted = register.red_note(pr) in {HANDED_BACK, FAILED_AGAIN}
    return noted and bool(head) and kept in {head, ""}


def rerun_running(pr: str, head: str, now: float, register: WaitingDrafts = WAITING) -> bool:
    """Whether ``pr``'s red ``head`` waits for the rerun asked on it, inside a run's length (issue #4418).

    On 25 December PR #4408's rerun was asked at 19:37 UTC. While it ran,
    the summary check still read failed, and the watch called the PR red and
    not handed back at 19:50. A note saying a rerun waits, with no rerun asked
    on this head, is not enough; nor is a rerun asked longer ago than a run lasts.
    """
    kept = register.red_note(_rerun_key(pr)).split()
    if register.red_note(pr) != WAITING_RERUN or not head or kept[:1] != [head]:
        return False
    waited = now - _float_or((kept[1:] or [""])[0], float("-inf"))
    return 0 <= waited < RERUN_RUNS_S


#: How long an asked rerun counts as still running, about one CI run (issue #4418).
RERUN_RUNS_S = 20 * 60


def _rerun_key(pr: str) -> str:
    """The note that keeps the head a pull request's rerun was asked on (issue #4418)."""
    return f"{pr}@rerun"


def waits_for_operator(snapshot: Mapping[str, object]) -> bool:
    """Whether the operator holds the red pull request back, so it waits for no hand-back (issue #3647).

    On 24 December PR #3631 changed CI's workflow files, carried ``needs:human``
    and was red. The merge pass said it waited for the operator, yet the watch
    called it red and not handed back after 20 minutes. A held PR waits for a person.
    """
    labels = snapshot.get("labels")
    names = labels if isinstance(labels, list) else []
    labelled = any(_label_name(label) == NEEDS_HUMAN_LABEL for label in names)
    return labelled or bool(snapshot.get("needs_human") or snapshot.get("ci_hold"))


def waits_for_author(snapshot: Mapping[str, object]) -> bool:
    """Whether the red pull request is on a branch dev-org did not open, so no engine owns it (issue #3933).

    On 24 December PR #3926 was a person's own and red. The merge pass passed
    it over as never merged, yet the watch called it red and not handed back
    after 21 minutes. Its red CI waits for its author. One naming no branch is judged.
    """
    branch = str(snapshot.get("branch") or "")
    return bool(branch) and not is_own_branch(branch)


def _label_name(label: object) -> str:
    """A label's name, lower-cased, whether the board gives it as a string or an object."""
    name = label.get("name") if isinstance(label, dict) else label
    return str(name or "").strip().lower()


def left_reason(pr: str, register: WaitingDrafts = WAITING) -> str:
    """The merge pass's reason for leaving a draft that advanced inside the stale bound."""
    if unproven_waits(pr, register):
        return UNPROVEN_WAITS
    return register.red_note(pr) or LEFT_FOR_DELIVERY


#: Why a ``criteria unproven`` draft is never released as stale (issue #4675).
UNPROVEN_WAITS = "a criteria-unproven draft waits on CI, which is green or still running; it is never stale"


def unproven_waits(pr: str, register: WaitingDrafts = WAITING) -> bool:
    """Whether ``pr`` is a ``criteria unproven`` draft CI still judges (issue #4675).

    The ready-on-CI round forgets a draft once CI fails it, so a draft still
    in the register has a green CI not yet turned ready, or one still running.
    """
    draft = register.get(pr)
    return draft is not None and bool(draft.unproven)


__all__ = [
    "DRAFTED_EVENT",
    "FAILED_AGAIN",
    "FROM_MAIN_EVENT",
    "HANDED_BACK",
    "PARTIAL_RELEASED_EVENT",
    "RELIEVED_EVENT",
    "SWEPT_EVENT",
    "TO_DELIVERY_EVENT",
    "TO_OWNER_EVENT",
    "WAITING_RERUN",
    "RedPrSweep",
    "handed_back",
    "left_reason",
    "noting",
    "partial_release_comment",
    "rerun_running",
    "waits_for_author",
    "waits_for_operator",
]
