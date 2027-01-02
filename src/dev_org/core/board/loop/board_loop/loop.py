"""Board loop: periodically pick clear eligible issues and deliver them, in parallel lanes.

Implements the loop part of issue #104: dev-org picks work from the board by
itself instead of waiting for someone to run ``deliver --issue N`` by hand.
Selection rules live in ``board.py``; this service owns the rhythm — fetch
the open issues, choose up to :attr:`BoardLoop.max_concurrent` of them,
deliver each, wait, repeat — and the safety: never more than
``max_concurrent`` deliveries in flight (DEL-R15's two), only when their
expected files do not overlap, and never two starts for the same issue.

How a delivery runs on its lane, drains and restarts is in ``lanes.py``;
how a failure is retried, parked or pauses the loop is in ``accounting.py``;
how a request to stop is noticed is in ``stopping.py``.

The board is the durable lease (A05): an issue with an open PR or an
existing branch is not eligible, so a crash or restart that left either one
cannot start a second owner for that issue. The in-process ``_started`` set
is the first line of that guarantee within one loop run; the board's
branch/PR state is the guarantee across runs, because the fetch path marks
owned issues before selection sees them.

A live delivery session is a second, cross-process line of that guarantee
(issue #406's ``no-double-delivery`` gate): a session that restarted
mid-suite can leave its issue open with no branch or PR yet, so a fresh
loop must not own it again. ``held_issues`` is the caller's contract that
answers which open issues a live session holds right now; before a pick the
loop skips each held issue with a reason naming its session, so no second
owner starts (issue #406).

The loop knows only callables — ``fetch``, ``select``, ``deliver``,
``held_issues`` — and never names an adapter or engine (ADR-DEV-012: the
core depends on contracts, never on concrete adapters). Wiring the real
board read, the session source, and the delivery runner is the caller's job
(the CLI). ``on_event`` carries every choice and result to the event log,
so the loop's work is auditable (A28).
"""

from __future__ import annotations

import time
from functools import partial
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop.accounting import FailureAccounting
from dev_org.core.board.loop.board_loop.delivered import pull_request_facts
from dev_org.core.board.loop.board_loop.lanes import RESTART_DRAIN_POLL_S, RESTART_WAIT_S, LaneRunner
from dev_org.core.board.loop.board_loop.look_overdue import LookWatchdog
from dev_org.core.board.loop.board_loop.policy import (
    CHECKS_BROKEN_AFTER,
    CHECKS_BROKEN_RECOVERY_S,
    DETERMINISTIC_FAILURE_REASONS,
    ENGINE_RECOVERY_S,
    ENGINE_UNHEALTHY_AFTER,
    PARK_AFTER_ATTEMPTS,
    RETRY_HOLD_LOOKS,
    TRANSIENT_FAILURE_REASONS,
    failure_engine,
    failure_failed_test,
    failure_reason,
)
from dev_org.core.board.loop.board_loop.run_state import RunState
from dev_org.core.board.loop.board_loop.selection import IssueSelection, issue_number
from dev_org.core.board.loop.board_loop.stopping import StopRequests
from dev_org.core.board.loop.board_loop.transit import TransitSteps
from dev_org.core.board.loop.board_loop.upkeep_watch import WATCH_POLL_S, UpkeepWatch, run_upkeep_watching
from dev_org.core.board.loop.limits import Places, grooms_after_pick
from dev_org.core.board.loop.loop_cycle import (
    CycleBackoff,
    fill_free_lanes,
    guarded_cycle,
    guarded_step,
    sleep_with_tick,
)
from dev_org.core.board.loop.loop_handover import mark_guard_passed
from dev_org.model.board.board import BoardIssue, edit_notice, pick
from dev_org.model.board.checkout_status import CheckoutStatus
from dev_org.model.board.waiting_blockers import no_eligible_payload

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping
    from pathlib import Path

    from dev_org.core.board.loop.already_on_main import AlreadyOnMain
    from dev_org.core.board.loop.board_loop.engine_lanes import EngineLanes
    from dev_org.core.board.loop.board_loop.hub_pause import HubPause
    from dev_org.core.board.loop.board_loop.quiet_lanes import QuietWatch
    from dev_org.core.board.loop.board_loop.silent_lanes import SilenceWatch
    from dev_org.core.merge.gate.review_retry import ReviewRetry
    from dev_org.core.observe.log.log import LoopLog
    from dev_org.core.plan.groom.idle_groom_round import Propose

#: How long to wait between iterations when the board is fetched again.
DEFAULT_INTERVAL_S = 60

#: How often the loop keeps the caller's view in order while it runs (TMUX-R23),
#: independent of the longer delivery-selection ``interval_s``. ``TMUX-R22``
#: needs a `delivery.started` window within 2 s and a `cleanup.done` window
#: gone within 5 s, so the ordering tick must run at least every 5 seconds even
#: while the loop sleeps 60 s between selection cycles.
DEFAULT_TICK_S = 5


class CheckoutStaleError(Exception):
    """The loop refused to start because its checkout is behind ``origin/main``.

    Carries the :class:`CheckoutStatus` that made it refuse, so the caller can
    name the commit the checkout has and the one it needs (t-GH-441).
    """

    def __init__(self, status: CheckoutStatus) -> None:
        """Keep the status and give the exception a one-line reason."""
        super().__init__(f"this checkout is behind origin/main (has {status.head}, needs {status.needed})")
        self.status = status


class BoardLoop(FailureAccounting, IssueSelection, LaneRunner, RunState, StopRequests, TransitSteps):
    """Pick clear eligible issues and deliver them, up to two lanes at once.

    ``fetch`` returns the open issues as the selector sees them; ``deliver``
    runs one delivery for a chosen issue; ``select_fn`` picks among the eligible
    candidates (defaults to ``board.pick``). ``on_event`` receives a loop
    event as ``(event_type, payload)`` for the audit trail, so every choice
    and result is auditable.

    The loop holds up to ``max_concurrent`` deliveries in flight at once
    (DEL-R15: two), each on its own lane. Each cycle the loop picks the best
    eligible issue whose expected files do not overlap any in-flight lane and
    starts it in parallel, so a second delivery begins while the first is
    still running. A lone direct call to :meth:`run_once` keeps the single,
    synchronous delivery behaviour used by the one-pass ``work`` and
    ``start`` entries.

    ``max_concurrent`` bounds how many deliveries run at once (DEL-R15:
    at most two, and only when their expected files do not overlap).
    Each in-flight delivery runs on its own lane; the loop starts a new
    lane only while a lane is free and the board holds an eligible issue
    whose expected files do not overlap the ones in flight.

    ``places`` measures how many deliveries the machine has room for, asked
    before each pick (issue #352); without it ``max_concurrent`` alone decides.
    ``engine_lanes`` gives each engine its own lane count (issue #2498), and
    ``held_lanes`` names the lane letters a draining loop beside this one
    still holds (issue #2495).

    ``stop_requested`` is the cross-process half of a graceful stop: a
    callable the loop polls at each cycle boundary (the loop-wide
    ``dev-org interrupt`` stores its request there). It returns the author
    who asked — such as ``"dev-org stop"`` — or None when no request is
    pending, so ``loop.stopping`` can name who stopped the loop (t-GH-828).
    The in-process half is ``request_stop``, called directly (by a signal
    handler or a test). The loop stops BETWEEN cycles and never cuts a
    running delivery; an in-flight delivery is allowed to finish before the
    loop returns.

    ``reconcile`` is the startup leftover-state step (t-GH-255): a
    callable run once before the first cycle, given the loop's dry-run
    flag, that lists and repairs leftover state. It is optional so an
    embedder that does not need startup reconciliation keeps the old
    surface.

    ``log`` is the loop's own writer (LOG-R5, LOG-R7): when given, the
    loop writes ``loop started`` before its first look, ``idle`` for a
    look that starts nothing, and ``loop stopped`` at the end, and
    closes the starts a dead loop left behind. It is optional so a
    caller that only needs the selection keeps the old surface.

    ``keep_board`` is the board-keeping step run at every look with the
    open issues (BOARD-R21). It is the caller's composition of the facts
    and a :class:`~dev_org.model.board.board_states.BoardKeeper`, so the loop
    stays unaware of how the board is read. A board that cannot be read
    makes the loop pick nothing (BOARD-R39); a failed write is reported
    and deliveries go on, and the keeper retries it at the next look.

    ``held_issues`` is the caller's answer to "which open issues does a
    live delivery session hold right now", external id to the session's
    name (issue #406, the ``no-double-delivery`` gate). When given, the
    loop skips each held issue before a pick, with a reason naming its
    session; when it cannot be read, the loop picks nothing this look
    rather than risk a second owner (issue #406). It is optional so an
    embedder that tracks no live sessions keeps the old surface.

    ``check_checkout`` is the refuse-at-start guard (t-GH-441): a callable
    asked once before the first cycle whether the checkout the loop runs
    from is behind ``origin/main``. It returns a
    :class:`CheckoutStatus`, or ``None`` when the checkout cannot be
    compared (an installed program, no remote); the loop refuses to run
    when it reports ``behind``, so a stale checkout never delivers work
    under rules it no longer has. Wiring the git comparison is the
    caller's job (the CLI); the loop knows only the contract.

    ``post_delivery`` is the caller's step run right after a delivery has
    returned (t-GH-439): the delivery record is fresh then, so the caller
    can wire the post-PR lifecycle — ``promote_if_green`` for a draft the
    record and checks have since made ready, and ``finalize_merged`` for
    an issue whose PR has merged — without the loop seeing a board or
    gateway. The loop only knows a callable, so the caller's closures
    carry the adapter (ADR-DEV-012). It receives the delivery's result
    and its return value rides on the ``loop.delivered`` event.

    ``measure_delivery`` is the caller's per-delivery work measurement
    (t-GH-501): after a delivery returns, the loop asks it once for how
    much work the resulting PR did — distinct commits and the diff size —
    and records its return on ``loop.delivered``. It receives the chosen
    issue, so the caller's closure finds the delivery's branch and PR and
    reads them through the concrete gateway; the loop knows only that a
    callable exists (ADR-DEV-012). The measurement is best-effort: a
    raising measure is swallowed and the delivery still lands, with the
    work unknown rather than guessed.

    ``tmux_tick`` is the loop's view-keeping step (issue #412, TMUX-R23):
    a plain callable the loop runs once per cycle so the caller keeps the
    one ``devorg`` tmux session in order while the loop runs. It is an
    optional contract, like ``reconcile`` and ``held_issues``, so the core
    never names a tmux command and can never start a tmux server itself
    (TMUX-R1, ADR-DEV-012); a raising tick is swallowed, because a view
    must never stop a delivery (TMUX-R28).

    ``merge_pass`` is the loop's own merge step (t-GH-462): a plain
    callable the caller wires to the promotion surface's merge pass, which
    arms every gated PR in one pass (issue #1376), so the loop merges its own green deliveries instead of a
    separate night-watch process. It is anonymous to the core
    (ADR-DEV-012): the loop only knows the contract — run one merge pass
    now — and the caller's closure carries the concrete gateway. It runs
    once per cycle and is best-effort: the loop never needs it to pick or
    deliver, so a raising pass is journaled and the cycle carries on.

    ``blockage_check`` is the loop's own blockage step (t-GH-462): a
    plain callable that detects a grind — an aborted delivery, a full
    disk, a run of failed deliveries — and writes the operator's BLOCKED
    notice. Like ``merge_pass`` it is anonymous and best-effort; a
    blockage is reported on the next cycle, never a reason to stop the
    loop itself.

    ``propose_splits`` is the loop's own split-proposal step (t-GH-755):
    a plain callable the caller wires to the split module's proactive
    flag, so an open delivery too large for one slice (BOARD-R5) gets
    ``needs:split`` once and, when a session can propose one, the
    ``split`` note — before it can run out of time and again. Like the
    merge pass and the blockage check it is anonymous (ADR-DEV-012) and
    best-effort: a raising pass is journaled, never a reason the loop stops
    picking or delivering. It runs at most once per 30 minutes (t-GH-1070):
    the board scan is slow and must not pace the starts.

    ``probe_engine`` is the loop's own engine-health question (t-GH-754):
    given an engine's name it answers whether that engine responds now.
    When deliveries fail in a row on one engine the loop stops starting
    new work on it, and ``probe_engine`` is asked each cycle whether it is
    healthy again; it is anonymous to the core (ADR-DEV-012) and
    best-effort, so the caller's closure carries the concrete reachability
    check. It is optional so an embedder without an unhealthy-engine stop
    keeps the old surface.

    ``escalate`` is the loop's own stuck-detection step (DEL-R59,
    t-GH-729): a plain callable the caller wires to the escalation
    policy, so dev-org notices from its own log that it is stuck and
    calls in a stronger engine before a person has to. Like the merge
    pass it is anonymous to the core (ADR-DEV-012) and best-effort; a
    raising step is journaled and the cycle carries on. It is optional
    so an embedder without the escalation step keeps the old surface.

    ``clock`` is the loop's own monotonic clock (t-GH-754), injectable so
    the 30-minute engine wait can be advanced in a test without real
    sleeping. It defaults to :func:`time.monotonic`.

    ``writing_code`` is the restart-phase contract (t-GH-878): a callable
    the caller wires to say whether an in-flight delivery is *still
    writing code*. It receives the issue a lane is delivering and returns
    True while the delivery is in the code-writing phase, False once it has
    only its local checks or its push left. A graceful restart asks it for
    each running lane and waits only for the ones that still write; a lane
    past writing is left to finish under the new loop, which adopts it
    through its durable lease and open branch/PR rather than starting it
    again. It is optional so an embedder without a phase probe keeps the
    old behaviour (the loop then treats every running lane as still
    writing), and the restart bound of :data:`RESTART_WAIT_S` still caps
    the wait either way. ``on_draining`` (t-GH-1098) replaces that wait: a restart names
    its in-flight issues so a fresh loop fills the free lanes; an empty list ends it.

    ``forgive_attempt`` takes one counted failed attempt off an issue (issue #4791):
    when broken local checks pause the loop, each issue in that streak gets its attempt back.
    """

    idle_groom: Propose | None = None  # the idle lane's groom step (issue #1224), set by the caller
    review_retry: ReviewRetry | None = None  # retry a PR sent back with a review (issue #1236)
    rework_relief: Callable[..., list[BoardIssue]] | None = None  # a split never holds a rework (issue #3620)
    already_on_main: AlreadyOnMain | None = None  # stop an issue whose work is on main (issue #1801)
    # Keeps a checks-broken pause for dev-org start, and hears it lifted (issue #5601).
    store_checks_pause: Callable[[dict[str, object] | None], None] | None = None
    checks_pause_lifted: Callable[[], bool] | None = None
    disk_low: Callable[[], Mapping[str, object] | None] | None = None  # a full disk: no start (issue #1882)
    hub_pause: HubPause | None = None  # a hub that lacks git or its key: no start (issue #5247)
    upkeep_poll_s: float = WATCH_POLL_S  # how often a running upkeep checks for a freed lane (issue #2542)
    look_dump_path: Path | None = None  # the state-folder file an overdue look's stacks go to (issue #3274)
    silence_watch: SilenceWatch | None = None  # ends a silent delivery so a drain exits (issue #5159)
    quiet_watch: QuietWatch | None = None  # one delivery.quiet for each silence, never an end (DEL-R18)

    def __init__(  # noqa: PLR0913 - fetch/deliver/select/on_event/stop/reconcile/log: distinct, caller-owned inputs
        self,
        *,
        fetch: Callable[[], list[BoardIssue]],
        deliver: Callable[[BoardIssue], object],
        select_fn: Callable[..., BoardIssue | None] = pick,
        on_event: Callable[[str, dict[str, object]], None] | None = None,
        stop_requested: Callable[[], str | None] | None = None,
        reconcile: Callable[[bool], list[object]] | None = None,
        log: LoopLog | None = None,
        keep_board: Callable[[list[BoardIssue]], None] | None = None,
        held_issues: Callable[[], Mapping[str, str]] | None = None,
        check_checkout: Callable[[], CheckoutStatus | None] | None = None,
        max_concurrent: int = 2,
        places: Callable[[], Places] | None = None,
        post_delivery: Callable[[object], object] | None = None,
        measure_delivery: Callable[[BoardIssue], object] | None = None,
        tmux_tick: Callable[[], None] | None = None,
        merge_pass: Callable[[], object] | None = None,
        blockage_check: Callable[[], bool] | None = None,
        propose_splits: Callable[[], object] | None = None,
        probe_engine: Callable[[str], bool] | None = None,
        escalate: Callable[[], object] | None = None,
        clock: Callable[[], float] | None = None,
        writing_code: Callable[[BoardIssue], bool] | None = None,
        on_draining: Callable[[list[BoardIssue], list[str]], None] | None = None,
        held_lanes: Callable[[], Collection[str]] | None = None,
        engine_lanes: EngineLanes | None = None,
        forgive_attempt: Callable[[str], None] | None = None,
    ) -> None:
        """Keep what the caller hands in, explained above, and start the run's memory."""
        self.fetch = fetch
        self.deliver = deliver
        self.select_fn = select_fn
        self.on_event = on_event or _no_event
        self.reconcile = reconcile
        self.log = log
        self.keep_board = keep_board
        self.held_issues = held_issues
        self.check_checkout = check_checkout
        self.max_concurrent, self.places = max_concurrent, places
        self.post_delivery = post_delivery
        self.measure_delivery = measure_delivery
        self.tmux_tick = tmux_tick
        self.merge_pass = merge_pass
        self.blockage_check = blockage_check
        self.propose_splits = propose_splits
        self.probe_engine = probe_engine
        self.escalate = escalate
        self.writing_code, self.on_draining = writing_code, on_draining
        self.held_lanes, self.engine_lanes = held_lanes, engine_lanes
        self.forgive_attempt = forgive_attempt
        self._clock = clock if clock is not None else time.monotonic
        self._remote_stop = stop_requested if stop_requested is not None else _never_stop
        self._start_run_state()

    def _refuse_stale_checkout(self) -> None:
        """Refuse to start when the checkout the loop runs from is behind.

        The refuse-at-start guard (t-GH-441): asked once before the first
        cycle, ``check_checkout`` says whether the running checkout is behind
        ``origin/main``. When it is, the loop refuses instead of delivering
        anything, emitting ``loop.refused`` and raising
        :class:`CheckoutStaleError` so the CLI names the commit it has and the
        one it needs and exits non-zero. A checkout that cannot be compared
        (``None``) is not refused.
        """
        if self.check_checkout is None:
            return
        status = self.check_checkout()
        if status is not None and status.behind:
            self._emit(
                "loop.refused",
                {"reason": "stale_checkout", "head": status.head, "needed": status.needed},
            )
            raise CheckoutStaleError(status)

    def run_once(self) -> BoardIssue | None:
        """One synchronous pass: fetch, choose, deliver. Returns the chosen issue or None.

        This is the single-lane surface used by the one-pass ``work`` and
        ``start`` entries: it runs one delivery to completion before
        returning. The periodic :meth:`run` delivers on parallel lanes
        instead, so a delivery started here never shares a lane.

        A delivered issue whose engine connection closes is a delivery
        failure like any other (t-GH-623): the cycle journals ``loop.failed``
        with the connection error and returns — it never propagates the
        exception out of the cycle, so a closed engine channel is a journaled
        failure, never a silent loop exit. The issue has been attempted, so it
        is still returned; it was picked, and its files were released.
        """
        if self.provider_pause.holds(self._emit):  # a provider refusal starts nothing (DEL-R20)
            return None
        candidates, chosen = self._select_candidate()
        if candidates is None:  # the look failed closed; leave it silent
            return None
        if chosen is None:
            self._write_idle(candidates)
            self._emit("loop.no_eligible", no_eligible_payload(candidates))
            return None
        number, files = self._record_pick(chosen)
        result: object = None
        try:
            result = self.deliver(chosen)
        except Exception as error:  # noqa: BLE001 - a failed delivery stays on the board for later
            # The delivery failed (an engine connection drop included); journal
            # it and move on, exactly like the parallel lane worker (t-GH-623).
            # Never re-raise: the loop must keep running and let the board pick
            # the issue again on a later try, not terminate on its behalf. A
            # refused delivery carries its full diagnosis (t-GH-615): the
            # ``loop.failed`` event names the why and the next step, so the
            # trace is never reduced to ``loop.failed: no engine key is set``.
            # A transient failure also earns its one retry, and a second failed
            # attempt parks the issue for the run (t-GH-752).
            self._record_failure(chosen, error)
        else:
            post = self.post_delivery(result) if self.post_delivery is not None else None
            payload: dict[str, object] = {
                "external_id": chosen.external_id,
                "result": str(result),
                "post": post,
            }
            payload |= pull_request_facts(result)  # the event names the PR (t-GH-851 AC3)
            work = self._measure_work(chosen)
            if work is not None:
                payload["work"] = work
            self._emit("loop.delivered", payload)
            self._spend_releases(chosen, result)  # issue #4067
            # A delivery that succeeded breaks any engine failure streak: it
            # answered, so a later failure starts over from one (t-GH-754). Its
            # local checks add to or break the checks-broken streak (issue #4791).
            self._reset_engine_health()
            self._account_delivered_checks(chosen, result)
        finally:
            # The delivery is no longer in flight now deliver() has returned,
            # so its declared files stop holding the interference gate.
            self._release_running(number=number, files=files)
            self._end_rework(chosen, result)
        return chosen

    def run_look(self, *, advance: Callable[[], None] | None = None) -> BoardIssue | None:
        """One look (GEN-R44, CLI-R39): advance what is in flight, then pick one.

        ``advance`` is the caller's step that moves every in-flight
        delivery as far as the clock allows — play what is due, finish
        what ended, merge what is green — before any new work is chosen.
        It runs first so a look never starts new work over work that is
        still moving. Then a synchronous pass picks and starts one clear
        eligible issue, if there is one. Returns the chosen issue or
        ``None``; the caller decides what the look prints.
        """
        if advance is not None:
            advance()
        return self.run_once()

    def run(
        self,
        *,
        max_cycles: int | None = None,
        sleep: Callable[[float], None] = time.sleep,
        interval_s: float = DEFAULT_INTERVAL_S,
        tick_interval_s: float = DEFAULT_TICK_S,
        dry_run: bool = False,
    ) -> int:
        """Run the loop and return how many deliveries were started.

        Each cycle fetches the board and, while a lane is free and the board
        holds an eligible issue whose expected files do not overlap the
        deliveries in flight, starts that delivery on a lane running parallel
        to the others (DEL-R15: at most ``max_concurrent``). A lane that
        finishes makes room for the next, so the loop keeps up to two
        deliveries moving across the whole run. Between cycles the loop
        sleeps ``interval_s`` and re-fetches, so work that appears later is
        picked up. ``max_cycles`` bounds the run for tests and one-shot
        invocations; ``None`` runs until interrupted. ``sleep`` and
        ``interval_s`` pace the periodic re-fetch and are injectable so tests
        run without real waiting.

        ``tick_interval_s`` is how often the caller's ordering tick
        (``tmux_tick``) runs while the loop waits between selection cycles
        (TMUX-R23, issue #412). It is independent of ``interval_s`` so the one
        ``devorg`` session stays in order at least every 5 seconds (TMUX-R22)
        while the loop sleeps up to 60 seconds between board looks. It is
        bounded by ``interval_s``, so ``--interval 0`` still runs the tick once
        per cycle rather than busy-waiting.

        ``dry_run`` is the startup-reconcile mode (t-GH-255): before the
        first cycle the loop runs its ``reconcile`` hook with the dry-run
        flag, so the leftover state is listed without being changed; it also
        skips starting real deliveries.
        """
        self._begin_run(interval_s=interval_s, dry_run=dry_run)
        deliveries = cycles = 0
        backoff = CycleBackoff(self._emit, interval_s)  # failed looks in a row slow the pause (t-GH-827)
        watchdog = self._watch_looks(interval_s)  # a look overdue writes every thread's stack (issue #3274)
        try:
            while (max_cycles is None or cycles < max_cycles) and not self._stopping():
                cycles += 1
                deliveries += backoff.run(self._cycle, passthrough=(CheckoutStaleError,))
                # Stop between cycles: an in-flight delivery may finish first; a request seen
                # while it ran is recorded as a request, not as its termination (issue #225).
                if self._stopping():
                    break
                # Pace the periodic re-fetch, except after the last bounded cycle.
                if max_cycles is None or cycles < max_cycles:
                    tick = None if self.tmux_tick is None else self._tick_tmux
                    # A freed lane, or a look one step short of too old, ends the pause (issue #2542).
                    wake = partial(self._look_due, backoff.pause_s - tick_interval_s)
                    sleep_with_tick(sleep, backoff.pause_s, tick_interval_s, tick, wake=wake)
            # A stop is always written down, whether seen after a cycle or at the top of the
            # next one: a stop seen only at the top used to end the loop with no event, so a
            # night loop vanished and nothing in the trace said who asked (10-11 Dec).
            if self._stopping():
                self._emit(
                    "loop.stopping",
                    {"deliveries": deliveries, "cycles": cycles, "requested_by": self._stop_source()},
                )
        finally:
            watchdog.stop()
            self._end_run(sleep=sleep, dry_run=dry_run)
        return deliveries

    def _begin_run(self, *, interval_s: float, dry_run: bool) -> None:
        """Before the first cycle: refuse a stale checkout, reconcile, log the start."""
        self._refuse_stale_checkout()
        mark_guard_passed()  # the watch may move the checkout from now on (issue #5505)
        self._upkeep_reads_sent_back = True
        if self.reconcile is not None:
            self.reconcile(dry_run)
        if self.log is not None and not dry_run:
            self.log.recover()
            self.log.started(interval_s=int(interval_s), running_at_once=self._lanes(), started_by="dev-org")

    def _watch_looks(self, interval_s: float) -> LookWatchdog:
        """Start the watchdog that writes every thread's stack when a look is overdue."""
        watchdog = LookWatchdog(
            clock=self._clock,
            last_look=lambda: self._last_look,
            # A stopping or draining loop picks nothing new, so a stale look there is no fault.
            lane_free=lambda: not self._stopping() and len(self._threads) < self.max_concurrent,
            look=lambda: guarded_cycle(self._cycle_pick, self._emit),
            emit=self._emit,
            interval_s=interval_s,
            dump_path=self.look_dump_path,
        )
        if interval_s > 0:
            watchdog.start(poll_s=interval_s)
        return watchdog

    def _end_run(self, *, sleep: Callable[[float], None], dry_run: bool) -> None:
        """After the last cycle: drain the lanes one of three ways, then log the stop."""
        # A restart stop with a hand-off names its in-flight issues for a fresh loop, then finishes
        # them (t-GH-1098); without one only lanes still writing code drain (t-GH-878).
        if self._remote_author is not None and self.on_draining is not None:
            self._drain_handing_off()
        elif self._remote_author is not None:
            self._drain_restart(sleep=sleep, poll=RESTART_DRAIN_POLL_S)
        else:
            self._join_lanes()
        self._abandon_split_step()  # the exit ends a split proposal still running (issue #5986)
        if self.log is not None and not dry_run:
            # The line names who wrote the stop request (LOG-R26), or nobody when none was written.
            asker = self._stop_source() if self._stopping() else None
            self.log.stopped(reason="operator", runs_on=self.log.running_issues, requested_by=asker)

    def _cycle(self) -> int:
        """One cycle: fill every free lane with an eligible non-overlapping issue.

        Returns how many deliveries the cycle started (t-GH-1070). The
        selection skips candidates whose files overlap an in-flight lane
        (issue #335); a full loop refuses a further start loudly (AC2). The
        slow upkeep runs after the pick (t-GH-2467), and the board is looked at
        again while it runs, so a free lane never waits on it (issue #2542).
        """
        round_start = self._clock()
        self._begin_cycle()
        self._look_tmux_tick()  # a raising step is one loop.cycle_failed, and the pick still runs (DEL-R47)
        quiet = self.quiet_watch
        if quiet is not None:
            guarded_step(
                "quiet_watch", lambda: quiet.look(dict(self._lane_issues).values(), self._emit), self._emit
            )
        started = 0
        try:
            started = self._cycle_pick()
            self._note_first_pick(round_start, started)
        finally:  # a failed look is written down, and the next one still comes
            watch = UpkeepWatch(
                look=lambda: guarded_cycle(self._cycle_pick, self._emit),
                look_due=self._look_due,
                poll_s=self.upkeep_poll_s,
                stopping=self._stopping,
            )
            started += run_upkeep_watching(self._run_upkeep, watch)
        return started

    def _cycle_pick(self) -> int:
        """Fill the free lanes once, then close the pass for the idle watch (issue #3613).

        The idle watch's events go to the event sink, whose idle lesson files any lesson (issue #3989).
        """
        try:
            return self._cycle_pick_pass()
        except Exception as error:
            self._look_pause.failed(error, self._emit)  # the look started nothing: say so once (DEL-R47)
            raise
        finally:
            ready = {i.external_id for i in self._last_peers if "ready" in i.labels}
            free_lanes = self.max_concurrent - len(self._threads)
            for event_type, payload in self._idle.pass_ended(
                self._clock(), free_lanes=free_lanes, ready=ready
            ):
                self.on_event(event_type, payload)

    def _cycle_pick_pass(self) -> int:
        """Fill the free lanes once and return how many deliveries started."""
        # The last empty look stays until this one is read, so a groom on the upkeep thread
        # never finds it blank while the watch looks again (issue #3628).
        self._last_look = self._clock()
        if self._hub_cannot_deliver():
            self._empty_look = None
            return 0
        started = self._cycle_pick_board()
        # Another pause that still stands keeps this one open: a resume line here would hide it.
        if started is not None and self._checks_paused_until is None:
            self._look_pause.went_through(self._emit)
        return started or 0

    def _cycle_pick_board(self) -> int | None:
        """Read the board and start what fits; None when the look failed closed and says nothing."""
        candidates, chosen = self._select_candidate()
        if chosen is not None or candidates is None:
            self._empty_look = None
        if candidates is None:
            return None
        if chosen is None:
            self._write_idle(candidates)
            self._emit("loop.no_eligible", no_eligible_payload(candidates))
            self._empty_look = candidates  # the upkeep grooms the backlog from it
            return 0
        places = None if self.places is None else self.places()  # measured before each pick (issue #352)
        named = {"external_id": chosen.external_id, "title": chosen.title}
        if self._lane_refused(places, named):  # no lane, or the machine is full (issue #4114)
            return 0
        started = fill_free_lanes(
            chosen,
            free_lanes=self._free_lanes(places),  # one lane for a mend the load guard let pass (issue #4417)
            has_free_lane=self._can_fill_lane,
            start=self._start_picked,
            next_pick=lambda: self._next_pick(candidates),
        )
        if grooms_after_pick(places, self.max_concurrent, running=len(self._threads)):
            self._empty_look = candidates  # lanes the pick left idle groom too (issue #4065)
        return started

    def _hub_cannot_deliver(self) -> bool:
        """Whether a full disk or a missing hub check keeps this look from starting anything."""
        if self._disk_pause.holds(self._ask_disk(), self._emit):  # the work or temp disk is full (DEL-R50)
            return True
        if self.provider_pause.holds(self._emit):  # the provider refused credit or the key (DEL-R20)
            return True
        return self.hub_pause is not None and self.hub_pause.holds(self._emit)

    def _ask_disk(self) -> Mapping[str, object] | None:
        """The shortage the disk guard handed in reports now, or None without a guard."""
        return None if self.disk_low is None else self.disk_low()

    def _notice_edits(self, issues: list[BoardIssue]) -> None:
        """Write one ``issue.edited`` line for a change since an attempt started.

        The attempt itself is untouched: it already has the text it started
        with (BOARD-R42). An issue that left the open board is skipped here,
        because a merged delivery and a closed issue look the same from the
        open list; the delivery path owns that ending. An attempt that has
        ended is forgotten, so an edit while nothing runs writes no line and
        the next pick starts from the new text.
        """
        self._forget_ended_attempts()
        by_id = {issue.external_id: issue for issue in issues}
        for external_id, started in self._attempt_text.items():
            current = by_id.get(external_id)
            if current is None or external_id in self._reported_edits:
                continue
            notice = edit_notice(started, current)
            if notice is not None:
                self._reported_edits.add(external_id)
                self._write_edit(current, notice, attempt=started.attempt)

    def _forget_ended_attempts(self) -> None:
        """Drop the starting text of every attempt no longer running, and its written edit line."""
        running = {str(number) for number in self._running_issues}
        for external_id in [key for key in self._attempt_text if key not in running]:
            del self._attempt_text[external_id]
            self._reported_edits.discard(external_id)

    def _write_edit(self, current: BoardIssue, notice: dict[str, str], *, attempt: int) -> None:
        """Send one ``issue.edited`` event naming the attempt; write its line if the issue has a number."""
        self._emit("issue.edited", {"external_id": current.external_id, "attempt": attempt, **notice})
        number = issue_number(current)
        if self.log is not None and number is not None:
            self.log.edited(issue=number, change=[notice["change"]], by=notice["by"], next=notice["next"])

    def _end_rework(self, chosen: BoardIssue, result: object) -> None:
        """Hand an attempt's end to the rework relief, which takes back a red release (issue #3679)."""
        ended = getattr(self.rework_relief, "ended", None)
        if ended is not None:
            ended(chosen.external_id, result, self._emit)

    def _emit(self, event_type: str, payload: dict[str, object]) -> None:
        """Send one loop event to the audit sink, then any relief of an idle spell it brings."""
        relieved = self._idle.note(event_type, payload)
        self.on_event(event_type, payload)
        for relief_type, relief in relieved:
            self.on_event(relief_type, relief)


def _no_event(event_type: str, payload: dict[str, object]) -> None:
    """Discard loop events when the caller supplied no audit sink."""
    del event_type, payload


def _never_stop() -> str | None:
    """The default stop_requested: no cross-process stop request is pending."""
    return None


__all__ = [
    "CHECKS_BROKEN_AFTER",
    "CHECKS_BROKEN_RECOVERY_S",
    "DEFAULT_INTERVAL_S",
    "DEFAULT_TICK_S",
    "DETERMINISTIC_FAILURE_REASONS",
    "ENGINE_RECOVERY_S",
    "ENGINE_UNHEALTHY_AFTER",
    "PARK_AFTER_ATTEMPTS",
    "RESTART_WAIT_S",
    "RETRY_HOLD_LOOKS",
    "TRANSIENT_FAILURE_REASONS",
    "BoardLoop",
    "CheckoutStaleError",
    "CheckoutStatus",
    "failure_engine",
    "failure_failed_test",
    "failure_reason",
]
