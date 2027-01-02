"""How the board loop picks the next issue at each look (issue #1915).

The methods here are mixed into :class:`BoardLoop`; they read the board,
skip what a live session holds or this run already started, ask the
selector for one clear issue, and name why every other open issue waits.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from dev_org.core.board.issues.inbox import accept_ready
from dev_org.core.board.loop.board_loop.fix_first import WaitingFix, hold_for_fixes, journal_change
from dev_org.core.board.loop.board_loop.human_wait import hold_for_human, human_wait_reason
from dev_org.core.board.loop.board_loop.open_pr_limit import (
    StuckPr,
    limit_to_mending,
    not_taken_reason,
    open_pr_count,
    stuck_mends,
)
from dev_org.core.board.loop.board_loop.policy import RETRY_HOLD_LOOKS
from dev_org.core.board.loop.limits import DEFAULT_OPEN_PR_LIMIT
from dev_org.core.board.loop.unpicked_reason import retry_hold_reason, started_reason
from dev_org.core.merge.gate.review_retry import ReviewRetry, skipped_payload
from dev_org.core.plan.modules import maintainers
from dev_org.foundation.support import memory_jump
from dev_org.model.board import stuck_work
from dev_org.model.board.board import AttemptText, BoardIssue, held_reason, slice_reasons
from dev_org.model.board.board_files import (
    declared_files,
    held_by_open_prs,
    held_by_sessions,
    held_files,
    hold_for_branches,
)
from dev_org.model.board.board_states import BoardUnreadableError, BoardWriteError
from dev_org.model.names.labels import STOPPED_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from dev_org.core.board.loop.board_loop.engine_lanes import EngineLanes
    from dev_org.core.board.loop.board_loop.label_writes import PendingLabelWrites
    from dev_org.core.board.loop.board_loop.without_pr import DeliveredPrs
    from dev_org.core.merge.gate.stuck_pr import StuckHandbacks


class IssueSelection:
    """The board loop's selection rules, mixed into :class:`BoardLoop`.

    The fields below are set by :class:`BoardLoop`; they are named here so
    the selection knows their types.
    """

    fetch: Callable[[], list[BoardIssue]]
    select_fn: Callable[..., BoardIssue | None]
    keep_board: Callable[[list[BoardIssue]], None] | None
    held_issues: Callable[[], Mapping[str, str]] | None
    review_retry: ReviewRetry | None
    #: The flow watch's rework relief: ``(issues, review_retry, emit)`` to what the pick sees (issue #3620).
    rework_relief: Callable[..., list[BoardIssue]] | None
    engine_lanes: EngineLanes | None
    #: At this many open, non-draft pull requests a free lane only mends one (issue #4671).
    open_pr_limit: int = DEFAULT_OPEN_PR_LIMIT
    #: The open, non-draft pull requests that stand still, which a free lane mends at the limit (issue #4732).
    stuck_prs: Callable[[], Iterable[StuckPr]] | None = None
    #: The issues a failure-diagnosis session works on, to what holds their files (issue #5437).
    diagnosing: Callable[[], Mapping[str, str]] | None = None
    #: This look's file sets of the diagnosed issues, each naming the session that holds it.
    _diagnosis_held: tuple[frozenset[str], ...] = ()
    #: This look's files of open pull requests whose issue has no ``## Actual files`` (issue #6101).
    _pr_held: tuple[frozenset[str], ...] = ()
    #: The loop's own sent-back pull requests no lane fixes yet, as the last look found them (issue #6675).
    _waiting_fixes: tuple[WaitingFix, ...] = ()
    #: When each stuck pull request was handed back below the limit (issue #6280).
    _stuck_handbacks: StuckHandbacks
    #: This look's copy of ``engine_lanes``, asking each engine's gate once (issue #4053).
    _look_lanes: EngineLanes | None
    _lane_engines: dict[str, str]
    _started: set[str]
    _round: int
    _first_seen: dict[str, int]
    _retry_at: dict[str, int]
    #: The label writes that have not reached GitHub, each holding its issue (BOARD-R39, issue #5738).
    label_writes: PendingLabelWrites
    _delivered: DeliveredPrs
    _last_peers: list[BoardIssue]
    _running_files: list[frozenset[str]]
    #: The files the issues a live session holds declare, read at each look (issue #5438).
    _held_files: tuple[frozenset[str], ...] = ()
    _running_issues: list[int]
    _attempt_text: dict[str, AttemptText]
    _failed_attempts: dict[str, int]
    _failure_reasons: dict[str, list[str]]

    def _emit(self, event_type: str, payload: dict[str, object]) -> None:
        raise NotImplementedError

    def _engine_blocking(self) -> str | None:
        raise NotImplementedError

    def _checks_blocking(self) -> str | None:
        raise NotImplementedError

    def _notice_edits(self, issues: list[BoardIssue]) -> None:
        raise NotImplementedError

    if TYPE_CHECKING:
        # TransitSteps, a later mixin, defines it: a stub here would shadow the real method.
        def _with_sent_back(self, issues: list[BoardIssue]) -> list[BoardIssue]: ...

    def _held(self) -> Mapping[str, str] | None:
        """The issues a live delivery session holds, or None when unreadable.

        ``held_issues`` is the caller's contract (ADR-DEV-012): it answers
        which open issues a live session holds right now, external id to the
        session's name. None means the source could not be read; the loop
        fails the look closed rather than risk a second owner for a held
        issue, in the same spirit as an unreadable board (BOARD-R39) — a
        quiet cycle costs less than the collision it prevents.
        """
        if self.held_issues is None:
            return {}
        try:
            mapping = self.held_issues()
        except Exception as error:  # noqa: BLE001 - an unreadable source is one answer: pick nothing
            self._emit("loop.held_unknown", {"error": str(error)})
            return None
        held = dict(mapping) if mapping else {}
        if self.review_retry is not None:
            self.review_retry.drop_held(held)  # a live session answers its release (issue #4067)
        return held

    def _filter_held(self, candidates: list[BoardIssue], held: Mapping[str, str]) -> list[BoardIssue]:
        """Skip every candidate a live delivery session holds.

        A candidate held by a live session (issue #406) is skipped before the
        pick, with a ``loop.skipped`` event whose reason names its session so
        the hold is visible in the flow. ``held`` is the live-held mapping the
        caller already read (an unreadable source fails the look closed in the
        caller), so a look reads it exactly once instead of twice (t-GH-574).
        """
        if not held:
            return candidates
        for issue in candidates:
            if (reason := held_reason(issue, held)) is not None:
                named = {"external_id": issue.external_id, "title": issue.title}
                self._emit("loop.skipped", {**named, "reason": reason})
        return [issue for issue in candidates if issue.external_id not in held]

    def _keep_board(self, issues: list[BoardIssue]) -> bool:
        """Run the board-keeping step at this look; False when it cannot run.

        BOARD-R39: when the board cannot be read, the loop picks nothing and
        never from a copy it remembers. When only a write fails, deliveries
        go on and the keeper tries the write again at the next look.
        """
        if self.keep_board is None:
            return True
        try:
            self.keep_board(issues)
        except BoardUnreadableError as error:
            self._emit("board.unreadable", {"error": str(error)})
            return False
        except BoardWriteError as error:
            self._emit("board.write_failed", {"error": str(error)})
        return True

    def _pickable(self, issue: BoardIssue) -> bool:
        """Whether the selection may consider this issue this look (t-GH-752).

        An issue this run started is never re-picked (A05) unless a review sent
        its PR back (issue #1236) or a transient failure released it, held for
        :data:`RETRY_HOLD_LOOKS` looks. A parked issue stays in ``_started``.
        """
        if issue.external_id in self._started or issue_number(issue) in self._running_issues:
            return False  # a send-back read beside the look may free a running issue (issue #2542)
        if self._held_back(issue.external_id):
            return False
        # An issue whose engine has every lane busy waits for one (issue #2498).
        # The look's copy asks each engine's gate once, whatever the candidate count (issue #4053).
        lanes = self._look_lanes or self.engine_lanes
        return lanes is None or lanes.has_lane(issue, self._lane_engines.values())

    def _held_back(self, external_id: str) -> bool:
        """Whether a retry hold or a label write not yet on GitHub keeps the issue out this look."""
        held_until = self._retry_at.get(external_id)
        if held_until is not None and self._round < held_until:
            return True
        return self.label_writes.reason(external_id) is not None

    def _select_candidate(self) -> tuple[list[BoardIssue] | None, BoardIssue | None]:
        """One look: fetch the board and pick one clear eligible issue, or None.

        Shared by the synchronous :meth:`run_once` and the parallel lanes of
        :meth:`run`. Returns ``(candidates, chosen)`` so the caller can name
        the silent-but-waiting issues when nothing is clear, or ``(None, None)``
        when the look failed closed (an unreadable board or an unreadable
        held-issue source) and must leave no trace of an idle. An issue already
        started this run is skipped, so a delivery that left no branch or PR is
        not re-started in a tight loop (t-GH-752); see :meth:`_pickable`.
        """
        self._begin_look_lanes()
        # The owner's ready takes an issue out of the inbox; a jump in memory is named (issue #6812).
        issues = accept_ready(memory_jump.watched("board_look", self.fetch, self._emit)())
        if not self._keep_board(issues):
            return None, None
        self.label_writes.retry(self._emit)  # BOARD-R39: a failed label write is tried at every look
        open_prs = open_pr_count(issues)  # counted before a send-back frees its issue's PR
        fetched, issues = issues, self._relieved(self._with_sent_back(issues))
        self._release_without_pr(fetched)
        self._notice_edits(issues)
        age = self._count_round(issues)
        candidates = [issue for issue in issues if self._pickable(issue)]
        self._hold_diagnosed(issues)
        # A live delivery session already owns some issues (issue #406): before
        # a pick the loop must not start a second owner, so each held candidate
        # is skipped with a reason naming its session. An unreadable held-issue
        # source fails the look closed, exactly like an unreadable board: both
        # come back as ``(None, None)`` so the caller leaves the look silent.
        held = self._held()
        if held is None:
            return None, None
        held_filtered = self._filter_held(candidates, held)
        candidates = held_filtered
        # The selection judges the one-way interference gate against the open
        # board, not just the candidates (t-GH-574): a candidate blocked by
        # another issue's open PR or branch must not start. Those holders are
        # open-board issues the selector otherwise never sees as candidates, so
        # the full board minus the live-held issues is handed to it as the peer
        # set — a live session already advances its own issue, so that issue
        # must never be picked as the holder to continue (issue #406).
        peers = self._peers(issues, held)
        self._last_peers = peers
        # A held issue's files are in flight too, even before its branch exists (issue #5438).
        self._held_files = tuple(held_by_sessions(issues, held))
        # An open PR the loop did not open holds the files GitHub says it changed (issue #6101).
        self._pr_held = tuple(held_by_open_prs(issues))

        def report_skip(issue: BoardIssue, reason: str) -> None:
            self._emit(
                "loop.skipped",
                {"external_id": issue.external_id, "title": issue.title, "reason": reason},
            )

        wait = self._board_wide_wait()
        if wait is not None:
            for issue in held_filtered:
                report_skip(issue, wait)
            return candidates, None

        # An issue whose open PR waits for a human is never delivered again (issue #6790).
        candidates = hold_for_human(candidates, report_skip)
        # Another issue's pushed dev-org branch with no pull request holds the files it changed (issue #6854).
        candidates = hold_for_branches(candidates, issues, report_skip)
        # At the open pull request limit a lane mends a sent-back PR, never starts new work (issue #4671).
        candidates = limit_to_mending(candidates, open_prs, self.open_pr_limit, report_skip)
        # While three of its own pull requests wait for a fix, a lane starts nothing new (issue #6675).
        candidates = hold_for_fixes(candidates, self._note_fixes(issues), report_skip)
        # Below the limit a stuck PR no delivery holds goes back first, never left to wait (issue #6280).
        chosen = self._mend_below_limit(open_prs, issues, held, age, peers)
        if chosen is None:
            chosen = self.select_fn(
                candidates,
                running_files=self._occupied_files(),
                age=age,
                on_skip=report_skip,
                peers=peers,
            )
            chosen = self._give_way(chosen, candidates, age, peers)
            chosen = chosen or self._mend_at_limit(open_prs, issues, held, age, peers)
        self._report_waiting_reasons(issues, chosen=chosen, held=held)
        return candidates, chosen

    def _note_fixes(self, issues: list[BoardIssue]) -> tuple[WaitingFix, ...]:
        """The sent-back pull requests no lane fixes yet; a change in the hold is journaled (issue #6675)."""
        answered = {} if self.review_retry is None else self.review_retry.answered
        fixes = tuple(
            WaitingFix(issue.external_id, getattr(answered.get(issue.external_id), "pr", None))
            for issue in issues
            if issue.continues_own_pr and self._pickable_fix(issue)
        )
        journal_change(self._waiting_fixes, fixes, self._emit)
        self._waiting_fixes = fixes
        return fixes

    def _pickable_fix(self, issue: BoardIssue) -> bool:
        """Whether no lane has taken this fix yet: not started this run and not running."""
        return issue.external_id not in self._started and issue_number(issue) not in self._running_issues

    def _mend_below_limit(
        self,
        open_prs: int,
        issues: list[BoardIssue],
        held: Mapping[str, str],
        age: dict[str, int],
        peers: list[BoardIssue],
    ) -> BoardIssue | None:
        """Below the limit, a stuck pull request due for a hand-back as a mend, or None (issue #6280).

        GitHub is asked only when the board shows an open pull request, the
        one case an issue can be skipped for having one; a board without one
        has nothing stuck and costs no read.
        """
        if not 0 < open_prs < self.open_pr_limit:
            return None
        return self._mend_stuck(issues, held, age, peers, self._stuck_handbacks.due)

    def _mend_at_limit(
        self,
        open_prs: int,
        issues: list[BoardIssue],
        held: Mapping[str, str],
        age: dict[str, int],
        peers: list[BoardIssue],
    ) -> BoardIssue | None:
        """At the limit, with nothing else picked, the oldest stuck pull request as a mend (issue #4732)."""
        if open_prs < self.open_pr_limit:
            return None
        return self._mend_stuck(issues, held, age, peers, _always)

    def _give_way(
        self,
        chosen: BoardIssue | None,
        candidates: list[BoardIssue],
        age: dict[str, int],
        peers: list[BoardIssue],
    ) -> BoardIssue | None:
        """A pick that failed twice waits behind ready work of its priority (issue #4785)."""

        def choose(pool: list[BoardIssue]) -> BoardIssue | None:
            return self.select_fn(
                pool, running_files=self._occupied_files(), age=age, on_skip=lambda _i, _r: None, peers=peers
            )

        return stuck_work.give_way(chosen, candidates, self._failed_attempts, choose)

    def _peers(self, issues: list[BoardIssue], held: Mapping[str, str]) -> list[BoardIssue]:
        """The open board the selection judges holders against: not started, not held by a session.

        An issue parked out of attempts still holds its files, as one that may not run again (BOARD-R46).
        """
        peers = [issue for issue in issues if issue.external_id not in held]
        kept = [issue for issue in peers if self._is_peer(issue)]
        return [_as_stopped(issue) if self._parked(issue) else issue for issue in kept]

    def _is_peer(self, issue: BoardIssue) -> bool:
        """Whether the issue is judged as a holder: not started this run, or parked out of attempts."""
        return issue.external_id not in self._started or self._parked(issue)

    def _parked(self, issue: BoardIssue) -> bool:
        """Whether this run parked the issue after failed attempts, so it may not run again."""
        key = issue.external_id
        running = issue_number(issue) in self._running_issues
        return key in self._started and key in self._failed_attempts and not running

    def _mend_stuck(
        self,
        issues: list[BoardIssue],
        held: Mapping[str, str],
        age: dict[str, int],
        peers: list[BoardIssue],
        due: Callable[[str], bool],
    ) -> BoardIssue | None:
        """The oldest stuck pull request's issue as a mend, or None (issue #4732, issue #6280).

        Nothing has to send the pull request back; ``due`` says which may go
        back this look. Each hand-back is journaled. When no lane takes any,
        each is named in a ``loop.skipped`` with the pull request and why.
        """
        if self.stuck_prs is None:
            return None
        skipped: list[tuple[BoardIssue, StuckPr, str]] = []
        for stuck, mend in stuck_mends(issues, (one for one in self.stuck_prs() if due(one.pr))):
            causes: list[str] = []
            cause = self._stuck_wait(mend, held)
            if cause is None:
                chosen = self.select_fn(
                    [mend],
                    running_files=self._occupied_files(),
                    age=age,
                    on_skip=lambda _issue, why, causes=causes: causes.append(why),
                    peers=peers,
                )
                if chosen is not None:
                    self._stuck_handbacks.record(
                        issue=mend.external_id, pr=stuck.pr, why=stuck.why, emit=self._emit
                    )
                    return chosen
                # A gate that holds the issue reports nothing to on_skip, so it is asked (issue #6967).
                cause = next(iter([*causes, *slice_reasons(mend, peers)]), "the selection left it waiting")
            skipped.append((mend, stuck, cause))
        for mend, stuck, cause in skipped:
            payload = {"external_id": mend.external_id, "title": mend.title, "pr": stuck.pr}
            self._emit("loop.skipped", {**payload, "reason": not_taken_reason(stuck, cause)})
        return None

    def _stuck_wait(self, issue: BoardIssue, held: Mapping[str, str]) -> str | None:
        """Why a stuck pull request's issue may not be mended this look, or None when it may."""
        key = issue.external_id
        if issue_number(issue) in self._running_issues:
            return "a lane already works on it"
        if key in held:
            return held[key]
        if (human := human_wait_reason(issue)) is not None:
            return human
        if (pending := self.label_writes.reason(key)) is not None:
            return pending
        return retry_hold_reason(self._retry_at.get(key), self._round) or self._lane_wait(issue)

    def _hold_diagnosed(self, issues: list[BoardIssue]) -> None:
        """Keep the expected files of every issue a diagnosis session works on taken this look (issue #5437).

        The failed lane freed them, and the session pushes its branch only at its end:
        on 28.12 the loop picked issue #5412 in that gap, beside issue #5378's diagnosis.
        """
        sessions = {} if self.diagnosing is None else self.diagnosing()
        self._diagnosis_held = tuple(
            held_files(declared_files(issue), holder=f"{issue.external_id}'s {sessions[issue.external_id]}")
            for issue in issues
            if issue.external_id in sessions
        )

    def _occupied_files(self) -> list[frozenset[str]]:
        """The files taken now: by each delivery in flight, each running diagnosis and each held issue."""
        return [*self._running_files, *self._diagnosis_held, *self._held_files, *self._pr_held]

    def _begin_look_lanes(self) -> None:
        """Give this look its own copy of the lanes, so a new look asks each gate again (issue #4053)."""
        lanes = self.engine_lanes
        self._look_lanes = None if lanes is None else lanes.for_look()

    def _relieved(self, issues: list[BoardIssue]) -> list[BoardIssue]:
        """The issues with each sent-back PR that only a pending split holds released (issue #3620)."""
        if self.rework_relief is None:
            return issues
        running = {
            issue.external_id
            for issue in issues
            if issue.external_id in self._started or issue_number(issue) in self._running_issues
        }
        # A rework already under way is left alone (issue #4002).
        return self.rework_relief(issues, self.review_retry, self._emit, running=running)

    def _count_round(self, issues: list[BoardIssue]) -> dict[str, int]:
        """Start a new round, note each issue's first round, and return every issue's age.

        An issue's age is how many rounds have passed since the loop first saw
        it; the selector uses it to keep an old issue from waiting forever.
        """
        self._round += 1
        for issue in issues:
            self._first_seen.setdefault(issue.external_id, self._round)
        return {external_id: self._round - first for external_id, first in self._first_seen.items()}

    def _board_wide_wait(self) -> str | None:
        """The reason the whole loop starts nothing new at this look, or None.

        Two waits hold every eligible issue at once, checked in this order so
        the first that holds names the skip and the next is not asked:

        - An engine went unhealthy: deliveries on it failed in a row, so the
          loop starts nothing new on it while it still merges and reports
          (t-GH-754).
        - The local checks failed the same way for two issues in a row: the
          loop paused on broken checks until the wait passes or the owner
          restarts it (t-GH-846, DEL-R64).

        Each eligible issue then waits with the cause named, so the stop is
        visible in the flow rather than a silent idle.
        """
        waits: tuple[tuple[Callable[[], str | None], str], ...] = (
            (self._engine_blocking, "the model engine {!r} is still down"),
            (self._checks_blocking, "the local checks are broken on test {!r}"),
        )
        for check, reason in waits:
            cause = check()
            if cause is not None:
                return reason.format(cause)
        return None

    def _next_pick(self, candidates: list[BoardIssue]) -> BoardIssue | None:
        """Choose once more from this cycle's look, against the lanes now running."""
        chosen = self.select_fn(
            [issue for issue in candidates if self._pickable(issue)],
            running_files=self._occupied_files(),
            age={key: self._round - first for key, first in self._first_seen.items()},
            on_skip=lambda _issue, _reason: None,  # the look already named each skip
            peers=[issue for issue in self._last_peers if self._is_peer(issue)],
        )
        return None if chosen is None or chosen.external_id in self._started else chosen

    def _report_waiting_reasons(
        self, issues: list[BoardIssue], *, chosen: BoardIssue | None, held: Mapping[str, str]
    ) -> None:
        """Name why every open issue the selection left unstarted is not a slice.

        The readiness gates — a missing ``ready`` label, an open dependency, an
        epic, an open PR or branch, a ``needs:`` label — sit in ``slice_reasons``
        and were silent: ``pick``'s ``on_skip`` names only interference and
        live-session holds, so an issue that waits on ``ready`` or a dependency
        produced no ``loop.skipped`` and the loop looked idle for no named
        reason (the 2026-12-05 night, when a stale checkout picked non-ready
        issues and a torn trace line preceded a silent loop). Each such issue is
        now named on the trail with its most fundamental reason, so the full
        event trail (``loop.skipped`` with reasons) shows why each open issue
        waits. A live-held issue was already reported by :meth:`_filter_held`,
        and an interference-hold by ``pick``'s ``on_skip``; those stay theirs.
        An issue this run started, or holds before a retry, is named too, so
        none is left out without a word (issue #1213).
        """
        chosen_id = None if chosen is None else chosen.external_id
        for issue in issues:
            key = issue.external_id
            if key in held or key == chosen_id:
                continue
            pickable = self._pickable(issue)
            reasons = slice_reasons(issue, issues) if pickable else [self._unpicked_reason(issue)]
            if reasons:
                self._emit("loop.skipped", skipped_payload(self.review_retry, issue, reasons))

    def _unpicked_reason(self, issue: BoardIssue) -> str:
        """Why an issue this run started, holds for a retry or has no lane for is left out (issue #1213)."""
        key = issue.external_id
        if (pending := self.label_writes.reason(key)) is not None:
            return pending
        if key not in self._started:
            held = retry_hold_reason(self._retry_at.get(key), self._round)
            return held or self._lane_wait(issue) or "held before a retry"
        running = issue_number(issue) in self._running_issues
        attempts = self._failed_attempts.get(key)  # None: no attempt of it failed this run
        return started_reason(
            running=running,
            attempts=attempts,
            reasons=self._failure_reasons.get(key, []),
            delivered=self._delivered.reason(key),
        )

    def _release_without_pr(self, fetched: list[BoardIssue]) -> None:
        """Release a delivered issue whose pull request is not open, or park it (issue #5186).

        ``fetched`` is the board as read: a sent-back issue's copy hides its open pull request.
        """
        running = {issue.external_id for issue in fetched if issue_number(issue) in self._running_issues}
        decided = self._delivered.look(fetched, started=self._started, running=running)
        for issue, line in decided.released:
            self._started.discard(issue.external_id)
            self._retry_at[issue.external_id] = self._round + RETRY_HOLD_LOOKS
            self._emit("loop.retry", {"external_id": issue.external_id, "line": line})
        for issue, reason in decided.parked:
            named = {"external_id": issue.external_id, "title": issue.title}
            self._emit("loop.parked", {**named, "reason": reason})

    def _lane_wait(self, issue: BoardIssue) -> str | None:
        """Why no engine lane takes the issue at this look, or None when one would (issue #4473)."""
        lanes = self._look_lanes or self.engine_lanes
        return None if lanes is None else lanes.wait_reason(issue, self._lane_engines.values())

    def _record_pick(
        self, chosen: BoardIssue, *, lane: str | None = None, model: str | None = None
    ) -> tuple[int | None, frozenset[str]]:
        """Record one picked issue as in flight; return (number, declared files).

        The issue joins the ``_started`` set, its declared files join ``_running_files`` so the
        interference gate holds them until the delivery finishes (issue #335), and the choice lands on
        the audit trail with the experts its files call for (issue #1458). ``lane`` names the delivery's
        lane (AC4): the lone synchronous deliverer of :meth:`run_once` has no lane, so it is unlabelled.
        ``model`` names the model the lane's engine runs it on, so a model trial reads from the journal.
        """
        self._started.add(chosen.external_id)
        self._delivered.picked(chosen.external_id)
        files = held_files(declared_files(chosen), holder=chosen.external_id)
        self._running_files.append(files)
        attempt = self._failed_attempts.get(chosen.external_id, 0) + 1
        self._attempt_text[chosen.external_id] = AttemptText(
            external_id=chosen.external_id,
            body=chosen.body,
            ready="ready" in chosen.labels,
            attempt=attempt,
        )
        number = issue_number(chosen)
        if number is not None:
            self._running_issues.append(number)
        payload: dict[str, object] = {"external_id": chosen.external_id, "title": chosen.title}
        payload["experts"] = maintainers.pick(files, maintainers.default_root()).as_payload()
        # The pick names the attempt's ordinal and how the previous attempt ended this run, so the
        # watch and ``dev-org status`` tell a retry from a new start (t-GH-851 AC3). ``attempt`` is
        # the failed-requests count plus one; ``previous_ended`` is the last failure reason when the
        # issue was tried earlier this run, or ``new`` for a first pick.
        previous = self._failure_reasons.get(chosen.external_id, [])
        payload["attempt"] = attempt
        payload["previous_ended"] = previous[-1] if previous else "new"
        payload.update({k: v for k, v in (("lane", lane), ("model", model)) if v is not None})
        self._emit("loop.picked", payload)
        return number, files

    def _spend_releases(self, chosen: BoardIssue, result: object) -> None:
        """Note the PR ``chosen`` ended on, and drop a release a ready one used up (issue #4067)."""
        self._delivered.ended(chosen.external_id, result)
        if self.review_retry is not None:
            self.review_retry.spend(result, chosen.external_id, self._started)


def _always(_pr: str) -> bool:
    """At the limit every stuck pull request may be mended at each look (issue #4732)."""
    return True


def issue_number(issue: BoardIssue) -> int | None:
    """An issue's number, or None when the board's id is not a number."""
    try:
        return int(issue.external_id)
    except ValueError:
        return None


def _as_stopped(issue: BoardIssue) -> BoardIssue:
    """The issue as a holder that may not run again: labelled ``stopped``, never advanced (BOARD-R46)."""
    return replace(issue, labels=issue.labels | {STOPPED_LABEL})


__all__ = ["IssueSelection", "issue_number"]
