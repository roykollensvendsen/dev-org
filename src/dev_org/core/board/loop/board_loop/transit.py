"""The board loop's per-cycle caller steps that keep open work moving (issue #1936).

The methods here are mixed into :class:`BoardLoop`. Each cycle the loop runs
the caller-wired tmux tick before the look, and the slow blockage check,
merge pass, split proposal, stuck detection and backlog groom after it
(t-GH-462, t-GH-2467, issue #2542). Every step is
a plain callable, anonymous to the core (ADR-DEV-012), and best-effort: a
raising step is journaled and the cycle carries on.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop.bounded_step import (
    ENDED,
    SPLIT_BOUND_S,
    BoundedStep,
    split_ended_late,
)
from dev_org.core.board.loop.limits import grooms_for, lane_refusal, lanes_for
from dev_org.core.board.loop.loop_cycle import guarded_cycle, guarded_step, look_step_failed
from dev_org.core.merge.gate.review_retry import ReviewRetry, reopened
from dev_org.core.plan.groom.idle_groom_round import Propose, groom_after_empty_look, groom_free_lanes
from dev_org.foundation.support import memory_jump
from dev_org.model.names.branches import MEND_TITLE_MARK

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable, Mapping

    from dev_org.core.board.loop.board_loop.bounded_step import Wait
    from dev_org.core.board.loop.limits import Places
    from dev_org.core.board.loop.loop_cycle import SplitCadence
    from dev_org.model.board.board import BoardIssue

    #: The caller's refill: the look's issues and the files in flight (issue #1531).
    type Refill = Callable[[list[BoardIssue], list[str]], object]

#: How old the last merge pass may grow before the upkeep runs one between its steps (issue #3977).
MERGE_GAP_S = 180.0


class TransitSteps:
    """The board loop's best-effort cycle steps, mixed into :class:`BoardLoop`.

    The fields below are set by :class:`BoardLoop`; they are named here so
    the steps know their types.
    """

    tmux_tick: Callable[[], None] | None
    merge_pass: Callable[[], object] | None
    blockage_check: Callable[[], bool] | None
    propose_splits: Callable[[], object] | None
    escalate: Callable[[], object] | None
    idle_groom: Propose | None
    review_retry: ReviewRetry | None
    _empty_look: list[BoardIssue] | None
    places: Callable[[], Places] | None
    max_concurrent: int
    _threads: dict[str, threading.Thread]
    _lane_issues: dict[str, BoardIssue]
    _sent_back_board: list[BoardIssue] | None
    _upkeep_reads_sent_back: bool
    _started: set[str]
    _round: int
    _running_issues: list[int]
    _split_cadence: SplitCadence
    _split_step: BoundedStep
    _clock: Callable[[], float]
    _last_merge: float | None
    split_bound_s: float = SPLIT_BOUND_S  # how long the split proposal may run (issue #3174)
    split_wait: Wait | None = None  # how the bound is waited; a test uses the loop's clock (issue #5986)
    machine_full: Callable[[], dict[str, object] | None] | None = None  # no start while full (issue #4114)
    _mend_alone: bool = False  # a mend passed the load guard, so the look starts it alone (issue #4417)
    cycle_begins: Callable[[], None] | None = None  # the cycle's board reads share one read (issue #6873)

    if TYPE_CHECKING:
        # Defined by BoardLoop; declared for the type checker only.
        def _emit(self, event_type: str, payload: dict[str, object]) -> None: ...
        def _groom_lane_block(self) -> str: ...

    def _tick_tmux(self) -> None:
        """Run the caller-wired tmux reconcile once per cycle, best-effort.

        ``TMUX-R23`` — while the loop runs, the caller's ``tmux_tick`` keeps the
        one ``devorg`` session in order; it is wired as a plain callable, so the
        core never names a tmux command or starts a server itself (ADR-DEV-012,
        TMUX-R1). A raising tick must never stop the loop: it is a view of the
        work, and a deliverable runs the same without tmux (TMUX-R28). The
        error is journaled as ``loop.tmux_tick_failed``; it used to pass in
        silence, so a tick that never worked showed nowhere (issue #5155).
        """
        if self.tmux_tick is None:
            return
        try:
            self.tmux_tick()
        except Exception as error:  # noqa: BLE001 - a tmux tick is best-effort, never a loop failure
            self._emit("loop.tmux_tick_failed", {"error": str(error)})

    def _begin_cycle(self) -> None:
        """Tell the caller a cycle begins, so every board read until the next shares one (issue #6873).

        A fault is one ``loop.cycle_failed`` naming ``cycle_begins``, and the cycle still runs.
        """
        if self.cycle_begins is not None:
            guarded_step("cycle_begins", self.cycle_begins, self._emit)

    def _look_tmux_tick(self) -> None:
        """The look's own tmux tick: a fault is one ``loop.cycle_failed`` naming ``tmux_tick`` (issue #5551).

        The ticks between looks keep :meth:`_tick_tmux`, so a lasting fault is
        written once per look, not every five seconds.
        """
        if self.tmux_tick is not None:
            guarded_step("tmux_tick", self.tmux_tick, self._emit)

    def guard_refill(self, refill: Refill) -> Refill:
        """The caller's refill; a fault is one ``loop.cycle_failed`` naming ``refill`` (DEL-R47, issue #6722).

        The refill runs inside the pick, so a fault let out would cost the look its pick.
        A look may pick several times; a lasting fault is written once per look.
        """
        written_in: list[int] = []

        def once_a_look(event_type: str, payload: dict[str, object]) -> None:
            if self._round not in written_in:
                written_in[:] = [self._round]
                self._emit(event_type, payload)

        def guarded(issues: list[BoardIssue], files: list[str]) -> None:
            guarded_step("refill", lambda: refill(issues, files), once_a_look)

        return guarded

    def _run_merge_pass(self) -> None:
        """Run the caller's merge pass, best-effort.

        t-GH-462: the loop runs its own merge step each cycle instead of a
        separate night-watch process. Since issue #1376 one pass arms
        auto-merge for every green, own, unprotected PR that clears the
        gates. The pass is anonymous to the core so
        it knows only the contract and never the concrete gateway
        (ADR-DEV-012). A raising pass is journaled as ``loop.merge_failed``
        and the cycle carries on: merging is a promotion step, never a
        reason the loop cannot pick or deliver. The look also writes one
        ``loop.cycle_failed`` naming the stage ``merge``, or the inner step the
        fault names, such as ``stall_watch`` (DEL-R47, issue #5551).
        """
        if self.merge_pass is None:
            return
        self._last_merge = self._clock()
        try:
            result = self.merge_pass()
        except Exception as error:  # noqa: BLE001 - a failed merge pass must not stop the loop
            self._emit("loop.merge_failed", {"error": str(error)})
            look_step_failed("merge", error, self._emit)
        else:
            self._emit("loop.merge", {"pass": str(result)})

    def _run_blockage_check(self) -> None:
        """Run the caller's blockage check, best-effort.

        t-GH-462: the loop detects a grind itself — an aborted delivery, a
        full disk, a run of failed deliveries — and writes the operator's
        BLOCKED notice, so the blockage check runs every round even without
        the night watch. Like the merge pass, the check is anonymous to the
        core and a raising check is journaled and carried on; a blockage is a
        report the operator reads, never a reason the loop stops itself.
        """
        if self.blockage_check is None:
            return
        try:
            blocked = self.blockage_check()
        except Exception as error:  # noqa: BLE001 - a failed check must not stop the loop
            self._emit("loop.blockage_check_failed", {"error": str(error)})
        else:
            self._emit("loop.blockage", {"blocked": bool(blocked)})

    def _run_propose_splits(self) -> None:
        """Run the caller's split-proposal step, at most once per 30 minutes.

        t-GH-755: dev-org flags an open delivery too large for one slice with
        ``needs:split`` (BOARD-R52). The scan took 3.5 minutes a cycle, so the
        cycles between skip it (t-GH-1070). A raising step is journaled and
        the cycle carries on: a split never stops picking or delivering.
        """
        if self.propose_splits is None or not self._split_cadence.due():
            return
        late = split_ended_late(self._emit, self._clock)
        try:
            outcome, result = self._split_step.run(
                self.propose_splits, self.split_bound_s, late=late, wait_for=self.split_wait
            )
        except Exception as error:  # noqa: BLE001 - a failed proposal must not stop the loop
            self._emit("loop.split_proposal_failed", {"error": str(error)})
            return
        if outcome != ENDED:  # it waits on GitHub or a model; the loop moves on (issue #3174)
            self._emit(f"loop.split_proposal_{outcome}", {"bound_s": self.split_bound_s})
            return
        self._emit("loop.split_proposal", {"flags": str(result)})

    def _abandon_split_step(self) -> None:
        """Journal a split proposal still running as the loop exits, which the exit ends (issue #5986)."""
        if self._split_step.abandon():
            self._emit("loop.split_proposal_abandoned", {"bound_s": self.split_bound_s})

    def _run_escalate(self) -> None:
        """Run the caller's stuck-detection step once per cycle, best-effort.

        DEL-R59 (t-GH-729): dev-org notices from its own log when it is stuck
        and calls in a stronger engine, before a person has to. The step is a
        plain callable the caller wires to the escalation policy, so it is
        anonymous to the core (ADR-DEV-012) and a raising step is journaled
        and the cycle carries on: a stuck-repair session is a way to unstick
        the loop, never a reason the loop cannot pick or deliver.
        """
        if self.escalate is None:
            return
        try:
            result = self.escalate()
        except Exception as error:  # noqa: BLE001 - a failed detection must not stop the loop
            self._emit("loop.escalation_failed", {"error": str(error)})
        else:
            self._emit("loop.escalation", {"outcome": str(result)})

    def _run_upkeep(self) -> None:
        """Run the slow upkeep steps of a round, after its pick (t-GH-2467).

        The merge pass with its waits on CI, the split proposal and the
        stuck detection took six to eight minutes after a restart while
        ready issues waited for free lanes. They keep open work moving, but
        never decide what to pick, so the round picks first and runs them
        after. The blockage check and the groom join them, so neither holds
        up a look at the board (issue #2542).
        """
        steps: tuple[tuple[str, object, Callable[[], object]], ...] = (
            ("sent_back", self.review_retry, lambda: guarded_cycle(self._read_sent_back, self._emit)),
            ("blockage_check", self.blockage_check, self._run_blockage_check),
            ("merge_pass", self.merge_pass, self._run_merge_pass),
            ("propose_splits", self.propose_splits, self._run_propose_splits),
            ("escalate", self.escalate, self._run_escalate),
            # The groom had no guard: its fault ended the upkeep as a failed look (issue #6056).
            ("idle_groom", self.idle_groom, lambda: guarded_step("groom", self._run_idle_groom, self._emit)),
        )
        for name, wired, step in steps:
            if wired is None:  # an unwired step does nothing, so it writes nothing
                step()
            else:
                self._timed_upkeep_step(name, step)
                self._merge_between_steps(after=name)

    def _merge_between_steps(self, after: str) -> None:
        """Run an extra merge pass when the last one began three minutes ago or more (issue #3977).

        The slow upkeep steps used to leave twelve to eighteen minutes
        between merge passes while green pull requests waited. The extra
        pass is journalled as ``loop.merge`` like the round's own one. A
        run that has not merged yet waits for the round's own pass.
        """
        if self.merge_pass is None or after == "merge_pass" or self._last_merge is None:
            return
        if self._clock() - self._last_merge < MERGE_GAP_S:
            return
        self._timed_upkeep_step("merge_pass", self._run_merge_pass)

    def _timed_upkeep_step(self, name: str, step: Callable[[], object]) -> None:
        """Run one upkeep step between a start and an end event, so a gap names its cause (issue #3142).

        The end event carries the process's memory before and after the step,
        and a rise over 500 MB also writes ``loop.memory_jump`` (issue #6812).
        """
        self._emit("loop.upkeep_step_started", {"step": name})
        began, memory = self._clock(), memory_jump.rss_mb()
        try:
            step()
        finally:
            seconds = round(self._clock() - began, 3)
            memory_fields = memory_jump.after_step(name, memory, self._emit)
            self._emit("loop.upkeep_step_ended", {"step": name, "seconds": seconds, **memory_fields})

    def _with_sent_back(self, issues: list[BoardIssue]) -> list[BoardIssue]:
        """The look's issues, with those a review or a red CI run sent back released.

        Reading each open pull request takes about twelve seconds, so the
        running loop leaves the reads to the upkeep and uses what it already
        knows (issue #2542). A single pass has no upkeep and reads at once.
        """
        if self.review_retry is None:
            return issues
        if self._upkeep_reads_sent_back:
            self._sent_back_board = issues
            return self.review_retry.as_answered(issues)
        return reopened(self.review_retry, issues, self._started, self._running_issues, self._emit)

    def _read_sent_back(self) -> int:
        """Ask about the last look's pull requests, for the next look to pick from.

        One issue at a time, so an issue a look starts meanwhile is seen as running.
        """
        issues, self._sent_back_board = self._sent_back_board or [], None
        for issue in issues:
            reopened(self.review_retry, [issue], self._started, self._running_issues, self._emit)
        return 0

    def _run_idle_groom(self) -> None:
        """Groom the backlog when the round's last look picked nothing (issue #1224).

        The lanes a draining loop still finishes do not count here (issue
        #3628): they kept the groom silent for a whole night after a restart.
        """
        candidates = self._empty_look
        if candidates is None:
            return
        block = self._groom_lane_block()
        if block:
            groom_after_empty_look(candidates, self.idle_groom, self._emit, lane_free=False, no_lane=block)
            return
        places = None if self.places is None else self.places()
        lanes = grooms_for(places, self.max_concurrent, running=len(self._threads))
        groom_free_lanes(candidates, self.idle_groom, self._emit, lanes=lanes)

    def _note_first_pick(self, round_start: float, started: int) -> None:
        """Trace how long a round took from its start to its first pick.

        Written only for a round that started a delivery, as
        ``loop.first_pick`` with the seconds since the round began, so the
        gap after a restart can be read from the trace (t-GH-2467).
        """
        if started <= 0:
            return
        seconds = round(self._clock() - round_start, 3)
        self._emit("loop.first_pick", {"seconds": seconds, "started": started})

    def _lane_refused(self, places: Places | None, named: Mapping[str, object]) -> bool:
        """Whether the chosen issue may not start: no free lane, or the machine is full.

        A refusal writes ``loop.skipped`` or ``loop.no_place``, a full machine
        ``loop.lane_held`` (issue #4114).
        """
        refusal = lane_refusal(places, named, running=len(self._threads), running_at_once=self.max_concurrent)
        if refusal is not None:
            self._emit(*refusal)
            return True
        return self._machine_holds_lane(named)

    def _machine_holds_lane(self, named: Mapping[str, object]) -> bool:
        """Whether the machine is too short of memory or too busy to start a delivery.

        The caller wires ``machine_full``; while it gives a payload the look
        starts nothing and writes ``loop.lane_held`` with the reason and both
        numbers, and the next look reads the machine again (issue #4114).
        """
        held = None if self.machine_full is None else self.machine_full()
        self._mend_alone = held is not None and self._mend_passes_load(named, held)
        if held is None or self._mend_alone:
            return False
        self._emit("loop.lane_held", {**named, **held})
        return True

    def _mend_passes_load(self, named: Mapping[str, object], held: Mapping[str, object]) -> bool:
        """Whether a red-main mend starts despite a high load (issue #4417).

        Nothing else can merge until the mend lands, so only a short memory
        or a second mend already running holds it.
        """
        if not str(named.get("title", "")).startswith(MEND_TITLE_MARK):
            return False
        if _memory_short(held):
            return False
        return not any(issue.title.startswith(MEND_TITLE_MARK) for issue in self._lane_issues.values())

    def _free_lanes(self, places: Places | None) -> int:
        """How many lanes this look may fill: only the mend's own while the load would hold the rest."""
        if self._mend_alone:
            return 1
        return lanes_for(places, self.max_concurrent) - len(self._threads)


def _memory_short(held: Mapping[str, object]) -> bool:
    """Whether a ``loop.lane_held`` payload names free memory under its floor."""
    free, floor = held.get("free_memory"), held.get("free_memory_floor")
    if not isinstance(free, int) or not isinstance(floor, int):
        return True  # a payload without both numbers is read as short, so it still holds
    return free < floor


__all__ = ["TransitSteps"]
