"""Board loop: periodically pick clear eligible issues and deliver them, in parallel lanes.

Implements the loop part of issue #104: dev-org picks work from the board by
itself instead of waiting for someone to run ``deliver --issue N`` by hand.
Selection rules live in ``board.py``; this service owns the rhythm — fetch
the open issues, choose up to :attr:`BoardLoop.max_concurrent` of them,
deliver each, wait, repeat — and the safety: never more than
``max_concurrent`` deliveries in flight (DEL-R15's two), only when their
expected files do not overlap, and never two starts for the same issue.

A delivery runs on its own lane. The loop starts a second delivery in
parallel while the first is still in flight as soon as the board holds a
second eligible issue whose expected files do not overlap the running one
(DEL-R15, issue #335's interference gate). Overlap, a shared lease, or one
engine lane having no free slot refuses the second start with a clear reason
in the trace (AC2). The ``loop.picked`` and ``loop.delivered`` events name
the lane that started each delivery (AC4).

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

A failed delivery is journaled and never terminates the loop (t-GH-623): a
delivery whose ``deliver`` raises — a closed engine connection included — is
recorded as ``loop.failed``, its files are released, and the loop carries on,
so the issue stays on the board for a later try. Neither the parallel lane
worker nor the synchronous :meth:`BoardLoop.run_once` cycle propagates a
delivery failure out of its cycle.

A failure that may pass on a second try gets one retry in the same run
(t-GH-752): when the raised exception names a transient reason (the engine
channel closed, a timeout, the engine changed nothing), the issue leaves
``_started`` and becomes pickable again after three looks, so a stalled
engine no longer parks the whole board until the next restart. The retry is
bounded: after two failed attempts in one run the issue is parked for that
run with a ``loop.parked`` event naming the attempt count and the reasons,
and only a fresh run may try it again.

A failure that a retry would only repeat parks the issue at once
(t-GH-753): when the raised exception names ``message_table``,
``verify_failed`` or ``already_started`` — a commit message the message
rules refuse, a result that cannot be verified, an issue another worker
already started — the issue is parked on its first failure with a
``loop.parked`` event naming the reason, because each try costs the attempt
and fails the same way; its fix is a corrected issue or a rule change, not
another retry. The loop knows only the exception's ``reason`` code and its
own two sets — the transient reasons and the deterministic ones — and which
concrete failure carries which code is the delivery's contract
(ADR-DEV-012).

A broken engine stops the loop picking before it burns the whole queue
(t-GH-754): when deliveries fail in a row on one engine — no credit, a
provider that is down, a model that is gone — and the raised exception names
that engine (its ``engine`` attribute, read like ``failure_reason`` reads the
code), the loop counts the streak. On the third consecutive failure it writes
``loop.engine_unhealthy`` and starts no new delivery on that engine, while it
still merges and reports (those steps are engine-independent). The stop is
per engine and spans issues; a delivery that succeeds resets the count. The
loop starts the engine again on its own after ``probe_engine`` answers true or
after :data:`ENGINE_RECOVERY_S` passes. Choosing another engine instead
(OD-BOARD-5) is deliberately out of scope.

Broken local checks do the same across the whole queue (t-GH-846, DEL-R64):
when two different issues in a row fail the local checks with the same failing
test — the exception names the test in its ``failed_test`` attribute, read like
``failure_reason`` reads the code — the loop writes ``loop.paused`` with the
reason ``checks_broken`` and the test's name, and starts no third delivery,
matching the pause DEL-R46 asks for when the engine fails. The two failures do
not count against their issues (DEL-R14). The pause ends after
:data:`CHECKS_BROKEN_RECOVERY_S` passes or when the owner starts the loop
again. Checking that the test passes on the main branch's GitHub checks is
deliberately out of scope for this first version.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.board import (
    AttemptText,
    BoardIssue,
    declared_files,
    edit_notice,
    files_overlap,
    held_reason,
    pick,
    slice_reasons,
)
from dev_org.core.board_states import BoardUnreadableError, BoardWriteError
from dev_org.core.delivery import DeliveryRefusedError
from dev_org.core.limits import (
    DeliveryRequirements,
    MachineResources,
    Placement,
    capacity_lanes,
    places,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from dev_org.core.log import LoopLog

#: How long to wait between iterations when the board is fetched again.
DEFAULT_INTERVAL_S = 60

#: How often the loop keeps the caller's view in order while it runs (TMUX-R23),
#: independent of the longer delivery-selection ``interval_s``. ``TMUX-R22``
#: needs a `delivery.started` window within 2 s and a `cleanup.done` window
#: gone within 5 s, so the ordering tick must run at least every 5 seconds even
#: while the loop sleeps 60 s between selection cycles.
DEFAULT_TICK_S = 5

#: The failure reasons a retry can pass on the next try (t-GH-752): the
#: engine's channel closed, the attempt ran out of time, or the engine made
#: no change. A failure carrying any other (or no) reason is permanent for
#: this run and is never re-picked here; :data:`DETERMINISTIC_FAILURE_REASONS`
#: park with a named ``loop.parked`` at once (t-GH-753), and the rest stay
#: parked in ``_started`` with no park event, exactly as before.
TRANSIENT_FAILURE_REASONS = frozenset({"engine_closed", "timeout", "no_change"})

#: The failure reasons a retry would only repeat (t-GH-753): a commit
#: message the message rules refuse, a result that cannot be verified, or an
#: issue another worker already started. A failure with one of these parks
#: the issue for the run at once with a ``loop.parked`` event naming the
#: reason — each try spends the attempt and fails the same way, so the fix
#: is a corrected issue or a rule change, never another retry. The issue
#: stays in ``_started``, so it is never picked again in this run.
DETERMINISTIC_FAILURE_REASONS = frozenset({"message_table", "verify_failed", "already_started"})

#: How many looks a transient failure holds its issue before the retry may be
#: picked again (t-GH-752). The 2026-12-12 night left a failed issue parked
#: for the whole run; the retry releases it but holds it a few looks, so a
#: tight failure cannot spin within the hold.
RETRY_HOLD_LOOKS = 3

#: How many failed attempts in one run park the issue for that run (t-GH-752).
#: The first transient failure gets one retry; a second failed attempt parks
#: the issue with ``loop.parked``, and only a fresh run may try it again.
PARK_AFTER_ATTEMPTS = 2

#: How many deliveries failing in a row on one engine mark it unhealthy
#: (t-GH-754). The loop then starts no new delivery on that engine — it would
#: otherwise spend the whole queue against a dead provider or model — and only
#: a successful probe or the wait below starts it again. The count is
#: consecutive and per engine: one delivery that succeeds resets it.
ENGINE_UNHEALTHY_AFTER = 3

#: How long an engine that went unhealthy stays stopped before the loop starts
#: it again on its own (t-GH-754): 30 minutes, unless ``probe_engine`` answers
#: true earlier. A stopped engine costs the queue nothing extra, so the wait is
#: long enough to let a transient provider outage pass before the loop spends
#: another delivery on it.
ENGINE_RECOVERY_S = 60 * 30

#: How many deliveries failing the local checks with the same failing test in a
#: row across different issues pause the loop (t-GH-846, DEL-R64). The loop
#: then writes ``loop.paused`` with the reason ``checks_broken`` and the test's
#: name and starts no further delivery — it would otherwise spend the whole
#: queue against a broken local check, as on the 2026-12-14 night when the
#: local checks failed the same way for 13 deliveries in a row.
CHECKS_BROKEN_AFTER = 2

#: How long the loop stays paused after two deliveries failed the local checks
#: with the same failing test (t-GH-846, DEL-R64): 30 minutes, matching the
#: engine's recovery wait (DEL-R46). A paused loop costs the queue nothing
#: extra, so the wait lets a broken check get fixed before the loop spends
#: another delivery on it; the owner starts it again sooner by restarting.
CHECKS_BROKEN_RECOVERY_S = 60 * 30

#: How long a graceful restart waits for a delivery that is still writing code
#: before it restarts at once and adopts the running delivery (t-GH-878). A
#: restart must not park an idle lane behind one long delivery, so once this
#: bound passes the loop restarts even with a lane in flight and lets the new
#: loop adopt that delivery through its durable lease and open branch/PR. The
#: 10-minute value is the AC3 guarantee that no lane waits longer than this
#: for a restart.
RESTART_WAIT_S = 10 * 60

#: How often a graceful restart re-asks whether an in-flight delivery is still
#: writing code, while it waits (t-GH-878). A bounded step toward the restart
#: bound: short enough that a delivery finishing its writing phase is adopted
#: without holding the restart, long enough that the wait does not busy-spin.
_RESTART_DRAIN_POLL_S = 5


@dataclass(frozen=True)
class CheckoutStatus:
    """The running checkout's position against ``origin/main`` (t-GH-441).

    The loop refuses to start when the checkout it runs from is behind the
    remote's main branch: it would deliver what the operator marked ready
    under rules it no longer has (the 2026-12-05 night, when a resurrected
    loop picked non-``ready`` issues from a checkout 45 commits behind).
    ``head`` is the commit the checkout has and ``needed`` the one the
    remote's main branch now is; both are short shas for the operator.
    """

    head: str
    needed: str
    behind: bool


class CheckoutStaleError(Exception):
    """The loop refused to start because its checkout is behind ``origin/main``.

    Carries the :class:`CheckoutStatus` that made it refuse, so the caller can
    name the commit the checkout has and the one it needs (t-GH-441).
    """

    def __init__(self, status: CheckoutStatus) -> None:
        """Keep the status and give the exception a one-line reason."""
        super().__init__(f"this checkout is behind origin/main (has {status.head}, needs {status.needed})")
        self.status = status


#: How many letter lane names the loop can form (``a``..``z``) before falling
#: back to numbered ``lane-<n>`` names (t-GH-463). Two lanes never need it,
#: but a larger ``max_concurrent`` in a configurable future stays unambiguous.
_LANE_LETTERS = 26


class BoardLoop:
    """Pick clear eligible issues and deliver them, up to two lanes at once.

    ``fetch`` returns the open issues as the selector sees them; ``deliver``
    runs one delivery for a chosen issue; ``select`` picks among the eligible
    candidates (defaults to ``board.select``). ``on_event`` receives a loop
    event as ``(event_type, payload)`` for the audit trail, so every choice
    and result is auditable.

    The loop holds up to ``max_concurrent`` deliveries in flight at once
    (DEL-R15: two), each on its own lane. Each cycle the loop picks the best
    eligible issue whose expected files do not overlap any in-flight lane and
    starts it in parallel, so a second delivery begins while the first is
    still running. A lone direct call to :meth:`run_once` keeps the single,
    synchronous delivery behaviour used by the one-pass ``work`` and
    ``start`` entries.
    """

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
        capacity: Callable[[], MachineResources] | None = None,
        requirements: DeliveryRequirements | None = None,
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
    ) -> None:
        """Bind the loop to its fetch, selection, delivery, and event sink.

        ``max_concurrent`` bounds how many deliveries run at once (DEL-R15:
        at most two, and only when their expected files do not overlap).
        Each in-flight delivery runs on its own lane; the loop starts a new
        lane only while a lane is free and the board holds an eligible issue
        whose expected files do not overlap the ones in flight.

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
        and a :class:`~dev_org.core.board_states.BoardKeeper`, so the loop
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
        callable the caller wires to the promotion surface's one-at-a-time
        merge pass, so the loop merges its own green deliveries instead of a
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
        best-effort: it runs once per cycle and a raising pass is journaled,
        never a reason the loop stops picking or delivering.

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
        the wait either way.
        """
        self.fetch = fetch
        self.deliver = deliver
        self.select_fn = select_fn
        self.on_event = on_event or _no_event
        self.reconcile = reconcile
        self.log = log
        self.keep_board = keep_board
        self.held_issues = held_issues
        self.check_checkout = check_checkout
        self.max_concurrent = max_concurrent
        #: The caller's machine measurement (t-GH-352): a callable that
        #: returns the machine's cores, free memory and free disk as
        #: :class:`MachineResources`. ``None`` (the default) means the loop
        #: never limits its lanes by the machine and runs up to
        #: ``max_concurrent`` as before. The measurement itself lives outside
        #: the core (ADR-DEV-011); the loop knows only the counts.
        self.capacity = capacity
        #: The minimum resources one delivery needs at once (t-GH-352). A
        #: caller that knows what one delivery on its machines really needs
        #: supplies these; the default floor is one test worker and half a
        #: gigabyte of memory and of disk.
        self.requirements = requirements or DeliveryRequirements.defaults()
        #: The last measured machine placement (t-GH-352), or None before the
        #: first measurement. The loop measures once at start and again before
        #: each pick, so a machine that fills up mid-run stops starting lanes.
        self._placement: Placement | None = None
        #: The last measured machine resources (t-GH-352), kept so a
        #: ``loop.no_place`` event can name how much of the short resource is
        #: free. None before the first measurement, like ``_placement``.
        self._capacity_resources: MachineResources | None = None
        self.post_delivery = post_delivery
        self.measure_delivery = measure_delivery
        self.tmux_tick = tmux_tick
        self.merge_pass = merge_pass
        self.blockage_check = blockage_check
        #: The loop's own split-proposal step (t-GH-755): a plain callable
        #: the caller wires to the split module's proactive flag and
        #: ``needs:split`` proposal notes, so an issue too large for one
        #: delivery is asked for a split before it can time out. Anonymous to
        #: the core (ADR-DEV-012), and best-effort like the merge pass: it
        #: runs once per cycle and a raising pass is journaled, never a reason
        #: the loop stops picking or delivering.
        self.propose_splits = propose_splits
        self.probe_engine = probe_engine
        #: The loop's own stuck-detection step (DEL-R59, t-GH-729): a plain
        #: callable the caller wires to the escalation policy, so dev-org
        #: notices from its own log that it is stuck and calls in a stronger
        #: engine. Anonymous to the core (ADR-DEV-012), and best-effort like
        #: the merge pass: it runs once per cycle and a raising step is
        #: journaled, never a reason the loop stops picking or delivering.
        self.escalate = escalate
        self.writing_code = writing_code
        self._clock = clock if clock is not None else time.monotonic
        #: The issues whose deliveries this run started, in step with
        #: ``_running_files``: the loop's best account of what is in flight.
        self._running_issues: list[int] = []
        #: Deliveries that failed in a row on each engine (t-GH-754): the count
        #: that, at :data:`ENGINE_UNHEALTHY_AFTER`, stops new deliveries on that
        #: engine. One delivery that succeeds resets the count, so it stays a
        #: streak and a single answered issue breaks it.
        self._engine_streak: dict[str, int] = {}
        #: The monotonic time after which each unhealthy engine may be started
        #: on its own again (t-GH-754), even without a successful probe: the
        #: engines land in here keyed by name, at ``now + ENGINE_RECOVERY_S``
        #: when the streak reached the stop. Missing keys mean the engine is
        #: healthy or already recovered.
        self._engine_resumes_at: dict[str, float] = {}
        #: How many deliveries failed the local checks with each failing test
        #: (t-GH-846): the count that, at :data:`CHECKS_BROKEN_AFTER`, pauses
        #: the loop with ``checks_broken``. Keyed by test name so two broken
        #: tests are told apart; a delivery that names a different or no test
        #: clears the streak, so it stays a run of the same test back to back.
        self._checks_streak: dict[str, int] = {}
        #: The external id of the last issue that failed the local checks with
        #: each test (t-GH-846): the pause needs two *different* issues in a
        #: row (DEL-R64), so the same issue retried after its own failure is
        #: not counted a second time.
        self._checks_last_issue: dict[str, str] = {}
        #: The monotonic time after which a checks-broken pause lifts on its
        #: own (t-GH-846), or None while the loop is not paused on broken
        #: checks. Set to ``now + CHECKS_BROKEN_RECOVERY_S`` when two issues
        #: failed the local checks with the same test; while set, the loop
        #: starts no new delivery until the time passes or a fresh run starts.
        self._checks_paused_until: float | None = None
        #: The failing test that holds the checks-broken pause now, when there
        #: is one (t-GH-846): named on the ``loop.paused`` event and in the
        #: skips written while paused, so the stop says what is broken.
        self._checks_blocking_test: str | None = None
        #: Issues this run has already started; they are never re-picked.
        self._started: set[str] = set()
        #: Declared files of the started deliveries, one frozenset per issue.
        #: The selection skips candidates whose expected files overlap one of
        #: these, so two deliveries never touch the same file concurrently
        #: (issue #335, interference gate).
        self._running_files: list[frozenset[str]] = []
        #: The live lanes: lane name -> the worker thread running that in-flight
        #: delivery (t-GH-463, DEL-R15). A delivery starts on a free lane and
        #: stays there until it finishes, so at most ``max_concurrent`` deliveries
        #: run at once. The lane names arrive on ``loop.picked``/``loop.delivered``.
        self._threads: dict[str, threading.Thread] = {}
        #: Lane name -> the issue that lane is delivering (t-GH-878). A graceful
        #: restart asks :attr:`writing_code` about each in-flight lane, so the
        #: loop can tell a delivery still writing code from one that only has its
        #: checks or its push left, and name what it waits for on the trace.
        self._lane_issues: dict[str, BoardIssue] = {}
        #: The selection round at which each open issue was first seen. The
        #: gap grows with every round the issue waits and is handed to the
        #: selection as its age, so a long-waiting issue is not starved
        #: (issue #335 AC5, ADR-DEV-023: anti-starvation aging).
        self._first_seen: dict[str, int] = {}
        #: What each attempt started with, so a later edit is noticed once
        #: without changing the attempt's text (BOARD-R42).
        self._attempt_text: dict[str, AttemptText] = {}
        #: Issues whose edit line was already written: one line each.
        self._reported_edits: set[str] = set()
        #: How many times each issue's delivery has failed this run (t-GH-752):
        #: the count decides whether a transient failure still gets its one
        #: retry, and how many attempts the ``loop.parked`` event names.
        self._failed_attempts: dict[str, int] = {}
        #: The failure reason codes of each issue's failed deliveries this run
        #: (t-GH-752), for the ``loop.parked`` event's ``reasons``.
        self._failure_reasons: dict[str, list[str]] = {}
        #: The selection round at which a retried issue may be picked again
        #: (t-GH-752): while the current round is before it, the issue stays
        #: out of the candidates, so the retry waits a few looks.
        self._retry_at: dict[str, int] = {}
        self._round = 0
        self._stop_requested = False
        self._remote_stop = stop_requested if stop_requested is not None else _never_stop
        #: The author a pending loop-wide stop names, memorised the first time
        #: the callable names one so two reads of the request do not disagree
        #: (t-GH-828). None while no cross-process stop is pending.
        self._remote_author: str | None = None

    def request_stop(self) -> None:
        """Ask the loop to stop at the next cycle boundary (graceful stop).

        A delivery already running is allowed to finish; the loop stops before
        it would start another (issue #225). A received interrupt request is
        reported as a request, not as a confirmed termination, until the loop
        records the stop. This is the in-process surface (a signal handler or
        a test calls it); the loop-wide ``dev-org interrupt`` arrives through
        the ``stop_requested`` callable.
        """
        self._stop_requested = True

    def _refresh_remote_author(self) -> None:
        """Read the loop-wide stop request once and remember its author.

        The cross-process surface (the shared ``loop-stop`` marker) names who
        asked the loop to stop, so ``loop.stopping`` can say the author
        (t-GH-828). When no request is pending the callable returns None and
        the author is re-read on the next poll, so a request that lands mid-run
        is still picked up; once a request names an author the author is kept
        so two reads of the request cannot disagree.
        """
        if self._remote_author is not None:
            return
        author = self._remote_stop()
        if author is not None:
            self._remote_author = author

    @property
    def requested_stop(self) -> bool:
        """Whether a graceful stop has been requested, in this process or from the loop-wide surface."""
        self._refresh_remote_author()
        return self._stop_requested or self._remote_author is not None

    def _stopping(self) -> bool:
        """Whether the loop should stop at the next boundary."""
        return self.requested_stop

    def _stop_source(self) -> str:
        """Who asked the loop to stop: a signal or caller here, or the marker's author.

        The cross-process request names its author (t-GH-828) — such as
        ``"dev-org stop"`` — so the stopping event says who, instead of only
        that the marker held. A marker that names no author (an empty or legacy
        one) is reported as ``author unknown``, so a stop no one can explain
        still stops the loop as before.
        """
        self._refresh_remote_author()
        if self._stop_requested:
            return "this process"
        return self._remote_author or "author unknown"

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
        return dict(mapping) if mapping else {}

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
            reason = held_reason(issue, held)
            if reason is not None:
                self._emit(
                    "loop.skipped",
                    {"external_id": issue.external_id, "title": issue.title, "reason": reason},
                )
        return [issue for issue in candidates if issue.external_id not in held]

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

        An issue this run has already started is never re-picked (A05), so the
        one way an issue returns to the candidates is the retry of a transient
        failure: the failure released it, and it stays here until
        :data:`RETRY_HOLD_LOOKS` looks have passed, so a tight failure cannot
        spin within the hold. A parked issue is still in ``_started`` and is
        therefore never pickable again in this run.
        """
        if issue.external_id in self._started:
            return False
        held_until = self._retry_at.get(issue.external_id)
        return held_until is None or self._round >= held_until

    def _select_candidate(self) -> tuple[list[BoardIssue] | None, BoardIssue | None]:
        """One look: fetch the board and pick one clear eligible issue, or None.

        Shared by the synchronous :meth:`run_once` and the parallel lanes of
        :meth:`run`. Returns ``(candidates, chosen)`` so the caller can name
        the silent-but-waiting issues when nothing is clear, or ``(None, None)``
        when the look failed closed (an unreadable board or an unreadable
        held-issue source) and must leave no trace of an idle. An issue already
        started this run is left for the selection to skip, so a delivery that
        left no branch or PR behind is not re-started in a tight loop; the one
        way an issue returns is the retry after a transient failure, held for a
        few looks so it cannot spin (t-GH-752).
        """
        issues = self.fetch()
        if not self._keep_board(issues):
            return None, None
        self._notice_edits(issues)
        self._round += 1
        for issue in issues:
            if issue.external_id not in self._first_seen:
                self._first_seen[issue.external_id] = self._round
        age = {
            external_id: self._round - first_round for external_id, first_round in self._first_seen.items()
        }
        candidates = [issue for issue in issues if self._pickable(issue)]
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
        peers = [
            issue
            for issue in issues
            if issue.external_id not in self._started and issue.external_id not in held
        ]

        def report_skip(issue: BoardIssue, reason: str) -> None:
            self._emit(
                "loop.skipped",
                {"external_id": issue.external_id, "title": issue.title, "reason": reason},
            )

        blocking = self._engine_blocking()
        if blocking is not None:
            # An engine went unhealthy: deliveries on it failed in a row, so
            # the loop starts nothing new on it while it still merges and
            # reports. Each eligible issue waits with the engine named, so the
            # stop is visible in the flow rather than a silent idle (t-GH-754).
            for issue in held_filtered:
                report_skip(issue, f"the model engine {blocking!r} is still down")
            return candidates, None

        checks_blocking = self._checks_blocking()
        if checks_blocking is not None:
            # The local checks failed the same way for two issues in a row: the
            # loop paused on broken checks, so it starts nothing new until the
            # wait passes or the owner restarts it. Each eligible issue waits
            # with the failing test named, so the stop is visible in the flow
            # rather than a silent idle (t-GH-846, DEL-R64).
            for issue in held_filtered:
                report_skip(issue, f"the local checks are broken on test {checks_blocking!r}")
            return candidates, None

        chosen = self.select_fn(
            candidates,
            running_files=self._running_files,
            age=age,
            on_skip=report_skip,
            peers=peers,
        )
        self._report_waiting_reasons(issues, chosen=chosen, held=held)
        return candidates, chosen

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
        """
        chosen_id = None if chosen is None else chosen.external_id
        for issue in issues:
            if issue.external_id in self._started or issue.external_id in held:
                continue
            if issue.external_id == chosen_id:
                continue
            reasons = slice_reasons(issue, issues)
            if not reasons:
                continue
            self._emit(
                "loop.skipped",
                {
                    "external_id": issue.external_id,
                    "title": issue.title,
                    "reason": reasons[0],
                },
            )

    def _record_pick(
        self, chosen: BoardIssue, *, lane: str | None = None
    ) -> tuple[int | None, frozenset[str]]:
        """Record one picked issue as in flight; return (number, declared files).

        The issue joins the ``_started`` set, its declared files join
        ``_running_files`` so the interference gate holds them until the
        delivery finishes (issue #335), and the choice lands on the audit
        trail. ``lane`` names the delivery's lane (AC4): the lone synchronous
        deliverer of :meth:`run_once` has no lane, so its pick is unlabelled.
        """
        self._started.add(chosen.external_id)
        files = declared_files(chosen)
        self._running_files.append(files)
        self._attempt_text[chosen.external_id] = AttemptText(
            external_id=chosen.external_id,
            body=chosen.body,
            ready="ready" in chosen.labels,
        )
        number = _issue_number(chosen)
        if number is not None:
            self._running_issues.append(number)
        payload: dict[str, object] = {"external_id": chosen.external_id, "title": chosen.title}
        # The pick names the attempt's ordinal and how the previous attempt
        # ended this run, so the watch and ``dev-org status`` tell a retry from
        # a new start (t-GH-851 AC3). ``attempt`` is the failed-requests count
        # plus one; ``previous_ended`` is the last failure reason when the issue
        # was tried earlier this run, or ``new`` for a first pick.
        previous = self._failure_reasons.get(chosen.external_id, [])
        payload["attempt"] = self._failed_attempts.get(chosen.external_id, 0) + 1
        payload["previous_ended"] = previous[-1] if previous else "new"
        if lane is not None:
            payload["lane"] = lane
        self._emit("loop.picked", payload)
        return number, files

    def _release_running(self, *, number: int | None, files: frozenset[str]) -> None:
        """Drop one delivery from the running account once it has finished.

        The delivery is no longer in flight once its worker returns (the
        runner is synchronous: a PR is open, or the attempt failed), so its
        declared files stop holding the interference gate. Only this one
        delivery's files and number are removed — the other lanes keep their
        hold (t-GH-463) — and the lifetime never outlives the delivery, so a
        long loop does not accumulate every issue it has ever delivered and
        skip any overlapping candidate forever (issue #335).
        """
        self._running_files = [other for other in self._running_files if other != files]
        if number is not None:
            self._running_issues = [n for n in self._running_issues if n != number]

    @staticmethod
    def _failure_payload(external_id: str, error: Exception) -> dict[str, object]:
        """The ``loop.failed`` payload for one delivery failure (t-GH-615).

        A refused delivery carries its full diagnosis: ``error`` (the short
        line), ``why`` (the cause) and ``next`` (the exact step). A failure
        that is not a refusal carries only its message. The payload is core
        policy, so the trace always names the why and the next step a refused
        delivery already formatted — never a bare ``loop.failed`` line.
        """
        payload: dict[str, object] = {"external_id": external_id, "error": str(error)}
        if isinstance(error, DeliveryRefusedError):
            payload.update(error.refusal.to_dict())
        return payload

    def _record_failure(self, chosen: BoardIssue, error: Exception, *, lane: str | None = None) -> None:
        """Account for one failed delivery: retry a transient one, park the rest.

        Shared by the synchronous :meth:`run_once` cycle and the parallel lane
        worker, so a failure is accounted once and the same way wherever it
        happened. The failure is journaled as ``loop.failed`` exactly as
        before. Then the failure's reason code (t-GH-752, t-GH-753) decides
        what the issue may do next this run:
          - a transient reason — the engine's channel closed, a timeout, no
            change — releases the issue from ``_started`` for one retry after
            :data:`RETRY_HOLD_LOOKS` looks, and a second failed attempt parks
            the issue;
          - a reason a retry would only repeat — the message table, a failed
            verification, an issue another worker already started — parks the
            issue for this run at once with a ``loop.parked`` event naming the
            reason;
          - anything else (no reason, a refusal) stays in ``_started`` as
            before: never re-picked this run, with no park event.
        Parking always keeps the issue in ``_started``, so it is never picked
        again in this run; only a fresh run may try it again. ``lane`` names
        the delivery's lane on both events when the failure came from a lane.
        """
        payload: dict[str, object] = self._failure_payload(chosen.external_id, error)
        if lane is not None:
            payload["lane"] = lane
        self._emit("loop.failed", payload)
        reason = failure_reason(error)
        count = self._failed_attempts.get(chosen.external_id, 0) + 1
        self._failed_attempts[chosen.external_id] = count
        if reason is not None:
            self._failure_reasons.setdefault(chosen.external_id, []).append(reason)
        if reason in DETERMINISTIC_FAILURE_REASONS:
            # A failure a retry would only repeat — a commit message the
            # message rules refuse, a result that cannot be verified, an issue
            # another worker already started — parks the issue for the run at
            # once: each try spends the attempt and fails the same way, so its
            # fix is a corrected issue or a rule change, not another retry.
            # The issue stays in ``_started``, so it is never picked again.
            self._park(chosen, count, lane)
        elif reason in TRANSIENT_FAILURE_REASONS and count < PARK_AFTER_ATTEMPTS:
            # The one retry: release the issue and hold it a few looks, so a
            # failure that may pass on a second try is tried again in this run
            # instead of waiting hours for the next restart (the 2026-12-12
            # night's ``loop.no_eligible``).
            self._started.discard(chosen.external_id)
            self._retry_at[chosen.external_id] = self._round + RETRY_HOLD_LOOKS
        elif count >= PARK_AFTER_ATTEMPTS:
            # The retry budget is spent: park the issue for this run. The
            # event names the attempts and every failure reason, so the trace
            # shows why the loop leaves it alone until it starts again.
            self._park(chosen, count, lane)
        engine = failure_engine(error)
        if engine is not None:
            streak = self._engine_streak.get(engine, 0) + 1
            self._engine_streak[engine] = streak
            if streak >= ENGINE_UNHEALTHY_AFTER:
                # A run of deliveries failed on this engine across issues; the
                # loop stops starting new work on it, while it still merges and
                # reports. ``resumes_at`` is when the loop will try the engine
                # again on its own unless a probe answers first (t-GH-754).
                resumes_at = self._clock() + ENGINE_RECOVERY_S
                self._engine_resumes_at[engine] = resumes_at
                self._emit(
                    "loop.engine_unhealthy",
                    {"engine": engine, "in_a_row": streak, "resumes_at": resumes_at},
                )
        self._account_failed_test_streak(chosen, error, reason)

    def _account_failed_test_streak(self, chosen: BoardIssue, error: Exception, reason: str | None) -> None:
        """Count a local-check failure's test toward the checks-broken pause (t-GH-846).

        A delivery that failed the local checks with the test ``failed_test``
        adds to that test's streak and clears every other test's streak, so the
        pause needs the same test's failures back to back. A failure that is
        not the local checks naming a test — a success clears here through its
        own reset, a differently-failing delivery breaks the run — stores no
        stale streak, so the last delivery's test never pauses the loop for
        one it did not actually fail on.
        """
        checks_test = failure_failed_test(error)
        if reason == "local_checks_failed" and checks_test is not None:
            for other in list(self._checks_streak):
                if other != checks_test:
                    self._checks_streak.pop(other, None)
                    self._checks_last_issue.pop(other, None)
            self._account_checks_broken(chosen, checks_test)
        else:
            self._reset_checks_streak()

    def _account_checks_broken(self, chosen: BoardIssue, failed_test: str) -> None:
        """Count one local-check failure toward the checks-broken pause (t-GH-846).

        A delivery that failed the local checks with the test ``failed_test``
        adds to that test's streak, unless the same issue just reported it (a
        single issue retried after its own failure is not a second *different*
        issue, DEL-R64). At :data:`CHECKS_BROKEN_AFTER` the loop pauses: it
        writes ``loop.paused`` with the reason ``checks_broken`` and the test's
        name and sets :attr:`_checks_paused_until`, so no third delivery starts.
        The two counted failures do not count against their issues (DEL-R14):
        the issues are left in ``_started`` exactly as the reason's own rule
        leaves them — never parked with an attempt count.
        """
        if self._checks_last_issue.get(failed_test) == chosen.external_id:
            # The same issue retried its own failure; not a second issue.
            self._checks_streak[failed_test] = 1
            self._checks_last_issue[failed_test] = chosen.external_id
            return
        streak = self._checks_streak.get(failed_test, 0) + 1
        self._checks_streak[failed_test] = streak
        self._checks_last_issue[failed_test] = chosen.external_id
        if streak >= CHECKS_BROKEN_AFTER:
            # Two different issues in a row failed the local checks with the
            # same test; the loop writes ``LOOP PAUSED`` and starts no third
            # delivery, exactly as DEL-R46 does for a failing engine. The
            # pause lifts after CHECKS_BROKEN_RECOVERY_S or when the owner
            # starts the loop again.
            self._checks_blocking_test = failed_test
            self._checks_paused_until = self._clock() + CHECKS_BROKEN_RECOVERY_S
            self._emit(
                "loop.paused",
                {
                    "reason": "checks_broken",
                    "test": failed_test,
                    "resumes": self._checks_paused_until,
                },
            )

    def _reset_checks_streak(self) -> None:
        """A delivery that did not fail the local checks breaks the checks streak.

        The streak is consecutive (t-GH-846, DEL-R64): one delivery that
        succeeded, or that failed for a different or unnamed test, breaks the
        run, so the pause needs the same failing test's failures back to back.
        Called on every successful delivery and on every failure that is not
        the local checks naming the test being counted.
        """
        self._checks_streak.clear()
        self._checks_last_issue.clear()

    def _park(self, chosen: BoardIssue, count: int, lane: str | None) -> None:
        """Park one issue for this run: ``loop.parked`` names attempts and reasons.

        Shared by the deterministic at-once park (t-GH-753) and the
        retry-budget park (t-GH-752). Both leave the issue in ``_started``
        (so it is never picked again in this run) and emit the same event,
        naming how many failures the issue has had and every reason, so the
        trace shows why the loop leaves it alone until a fresh run starts.
        ``lane`` names the delivery's lane when the failure came from a lane.
        """
        parked: dict[str, object] = {
            "external_id": chosen.external_id,
            "title": chosen.title,
            "attempts": count,
            "reasons": list(self._failure_reasons.get(chosen.external_id, [])),
        }
        if lane is not None:
            parked["lane"] = lane
        self._emit("loop.parked", parked)

    def _reset_engine_health(self) -> None:
        """A successful delivery breaks any running failure streak (t-GH-754).

        The count is consecutive, so one issue that a broken-looking engine
        actually delivered resets it: the engine answered, so a later failure
        starts the streak over from one, not from where it was. Clearing on
        every success keeps this honest and restarts a stopped engine (AC2).
        """
        self._engine_streak.clear()
        self._engine_resumes_at.clear()

    def _probe_engine(self, engine: str) -> bool:
        """Ask the caller whether ``engine`` answers now; False when unsure."""
        if self.probe_engine is None:
            return False
        try:
            return bool(self.probe_engine(engine))
        except Exception:  # noqa: BLE001 - a failed probe never fails the loop
            return False

    def _engine_blocking(self) -> str | None:
        """The engine that blocks new deliveries now, or None when none does.

        Each cycle an unhealthy engine is asked through ``probe_engine``
        whether it answers again, and when it does — or when the 30-minute
        wait (:data:`ENGINE_RECOVERY_S`) has passed — the loop clears the stop
        and lets new deliveries start on it again (AC2). A still-unhealthy
        engine returns its name so the selection starts nothing new.
        """
        for engine, resumes_at in list(self._engine_resumes_at.items()):
            if self._probe_engine(engine) or self._clock() >= resumes_at:
                self._engine_streak.pop(engine, None)
                self._engine_resumes_at.pop(engine, None)
        return next(iter(self._engine_resumes_at), None)

    def _checks_blocking(self) -> str | None:
        """The failing test that blocks new deliveries now, or None when none does.

        t-GH-846 (DEL-R64): when two different issues in a row failed the local
        checks with the same test, the loop paused until
        :data:`CHECKS_BROKEN_RECOVERY_S` passes, at which point it clears the
        pause and lets new deliveries start on their own. A still-paused loop
        returns the failing test's name so the selection starts nothing new — a
        check that failed for every issue is presumably still broken.
        """
        until = self._checks_paused_until
        if until is None:
            return None
        if self._clock() >= until:
            self._checks_paused_until = None
            self._checks_blocking_test = None
            self._reset_checks_streak()
            return None
        return self._checks_blocking_test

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
        candidates, chosen = self._select_candidate()
        if candidates is None:  # the look failed closed; leave it silent
            return None
        if chosen is None:
            self._write_idle(candidates)
            self._emit("loop.no_eligible", {"open": [i.external_id for i in candidates]})
            return None
        number, files = self._record_pick(chosen)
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
            if isinstance(result, dict):
                pr = result.get("pr")
                if pr is not None:
                    payload["pr"] = pr  # the loop.delivered event names the PR (t-GH-851 AC3)
            work = self._measure_work(chosen)
            if work is not None:
                payload["work"] = work
            self._emit("loop.delivered", payload)
            # A delivery that succeeded breaks any engine failure streak and
            # any checks-broken streak: it answered, so a later failure starts
            # over from one (t-GH-754; t-GH-846, DEL-R64).
            self._reset_engine_health()
            self._reset_checks_streak()
        finally:
            # The delivery is no longer in flight now deliver() has returned,
            # so its declared files stop holding the interference gate.
            self._release_running(number=number, files=files)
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
        self._refuse_stale_checkout()
        if self.reconcile is not None:
            self.reconcile(dry_run)
        # At start the loop measures the machine once (t-GH-352): a machine
        # too small for two binds the lanes below ``running_at_once`` before
        # any look, so the loop's start line names the count it will run as
        # the effective at-once number (the tighter of the machine's places
        # and the configured count).
        self._measure_capacity()
        if self.log is not None and not dry_run:
            self.log.recover()
            self.log.started(
                interval_s=int(interval_s),
                running_at_once=self._lanes(),
                started_by="dev-org",
            )
        deliveries = 0
        cycles = 0
        try:
            while (max_cycles is None or cycles < max_cycles) and not self._stopping():
                cycles += 1
                deliveries += self._cycle()
                # Stop between cycles: an in-flight delivery is allowed to
                # finish before the loop stops; the request that arrived while
                # it ran is recorded here as a request, not as a termination
                # of that delivery (issue #225).
                if self._stopping():
                    break
                # Pace the periodic re-fetch, except after the last bounded cycle.
                if max_cycles is None or cycles < max_cycles:
                    self._sleep_with_tick(sleep, interval_s, tick_interval_s)
            # A stop is always written down, whenever it was seen: after a
            # cycle, or at the top of the next one when the request arrived
            # during the pause. A stop seen only at the top used to end the
            # loop with no event at all, so a night loop vanished with a clean
            # exit and nothing in the trace said who asked (10-11 Dec).
            if self._stopping():
                self._emit(
                    "loop.stopping",
                    {"deliveries": deliveries, "cycles": cycles, "requested_by": self._stop_source()},
                )
        finally:
            # A stop that came from the loop-wide marker (the ``dev-org
            # interrupt``/``stop`` a restart writes) drains only the deliveries
            # still writing code and then lets the new loop adopt the rest, so
            # the restart is not parked behind one long delivery (t-GH-878). Any
            # other stop — a same-process ``request_stop``, a bounded
            # ``max_cycles`` run — lets every in-flight lane finish before the
            # loop returns, so a one-cycle run still shows the delivery it
            # started as delivered.
            if self._remote_author is not None:
                self._drain_restart(sleep=sleep, poll=_RESTART_DRAIN_POLL_S)
            else:
                self._join_lanes()
            if self.log is not None and not dry_run:
                self.log.stopped(reason="operator", runs_on=self.log.running_issues)
        return deliveries

    def _cycle(self) -> int:
        """One cycle: pick one eligible non-overlapping issue and run it on a free lane.

        Returns 1 when the cycle started a delivery, else 0. The selection
        skips candidates whose files overlap an in-flight lane (issue #335);
        when every lane is busy, the chosen candidate is skipped with a
        reason naming the running count, so a full loop refuses a further
        start loudly instead of silently (AC2).
        """
        self._tick_tmux()
        # The loop's own transit steps run before any selection: they keep the
        # deliveries already open moving — merge a green one, detect a
        # blockage — before the look starts new work (t-GH-462, the loop runs
        # its own merge pass, so the night watch is retired). Both are
        # best-effort and anonymous to the core (ADR-DEV-012).
        self._run_merge_pass()
        self._run_blockage_check()
        self._run_propose_splits()
        self._run_escalate()
        candidates, chosen = self._select_candidate()
        if candidates is None:  # the look failed closed; leave it silent
            return 0
        if chosen is None:
            self._write_idle(candidates)
            self._emit("loop.no_eligible", {"open": [i.external_id for i in candidates]})
            return 0
        # Before this pick the loop measures the machine again (t-GH-352): a
        # machine too small for two, or one that filled up while deliveries
        # ran, binds the lanes below ``max_concurrent``. When the configured
        # count is not the tightest bound and the machine is already full,
        # the pick finds no free place: it starts nothing, writes
        # ``loop.no_place`` naming the short resource and how much is free,
        # and leaves the issue ready for the next look (AC2).
        self._measure_capacity()
        if self._machine_binds() and len(self._threads) >= self._lanes():
            self._emit_no_place(chosen)
            return 0
        if len(self._threads) >= self.max_concurrent:
            self._emit(
                "loop.skipped",
                {
                    "external_id": chosen.external_id,
                    "title": chosen.title,
                    "reason": (
                        "the loop already runs "
                        f"{len(self._threads)} deliveries at once (max {self.max_concurrent})"
                    ),
                },
            )
            return 0
        lane = self._free_lane()
        number, files = self._record_pick(chosen, lane=lane)
        self._start_lane(lane, chosen, number=number, files=files)
        return 1

    def _measure_capacity(self) -> Placement | None:
        """Measure the machine afresh and return its placement, or None when no machine is wired.

        The caller's ``capacity`` callable answers the machine's cores, free
        memory and free disk; the core turns those counts into a
        :class:`Placement` with the pure :func:`places` (t-GH-352). A raising
        or absent measurement is treated as no measurement: the loop keeps
        its last known placement, and a loop with no machine to measure runs
        up to ``max_concurrent`` as before.
        """
        if self.capacity is None:
            return None
        try:
            resources = self.capacity()
        except Exception:  # noqa: BLE001 - a failed measurement never fails the loop
            return self._placement
        if not isinstance(resources, MachineResources):
            return self._placement
        self._capacity_resources = resources
        self._placement = places(resources, self.requirements)
        return self._placement

    def _lanes(self) -> int:
        """The lanes the loop opens: the machine's places, capped, at least one.

        The loop delivers at most ``min(max_concurrent, places)`` at once,
        never fewer than one (t-GH-352): a machine that fits one delivery
        still runs its one lane rather than none. With no machine measured
        this is ``max_concurrent`` — the loop opens its configured window.
        """
        placement = self._placement
        if placement is None:
            return self.max_concurrent
        return capacity_lanes(placement, self.max_concurrent)

    def _machine_binds(self) -> bool:
        """Whether the machine, not the configured count, is the tightest bound.

        True only when a machine is measured and its places cap the lanes
        below ``max_concurrent``: then a full window is a *resource* full,
        reported as ``loop.no_place``, rather than the ordinary configured
        full the existing skip line reports.
        """
        placement = self._placement
        return placement is not None and placement.places < self.max_concurrent

    def _emit_no_place(self, chosen: BoardIssue) -> None:
        """Write ``loop.no_place`` for a pick with no free place on the machine.

        Names the short resource and how much of it is free, so the operator
        sees on the trace which resource set the count and where the machine
        stands. The issue is not recorded as started, so it stays ready for
        the next look (t-GH-352 AC2).
        """
        placement = self._placement
        limiting = "cores" if placement is None else placement.limiting
        resources = self._capacity_resources
        if resources is None or limiting == "cores":
            free = resources.cores if resources is not None else self._lanes()
        elif limiting == "memory":
            free = resources.free_memory_bytes
        else:
            free = resources.free_disk_bytes
        self._emit(
            "loop.no_place",
            {
                "external_id": chosen.external_id,
                "title": chosen.title,
                "limiting": limiting,
                "free": free,
            },
        )

    def _tick_tmux(self) -> None:
        """Run the caller-wired tmux reconcile once per cycle, best-effort.

        ``TMUX-R23`` — while the loop runs, the caller's ``tmux_tick`` keeps the
        one ``devorg`` session in order; it is wired as a plain callable, so the
        core never names a tmux command or starts a server itself (ADR-DEV-012,
        TMUX-R1). A raising tick must never stop the loop: it is a view of the
        work, and a deliverable runs the same without tmux (TMUX-R28).
        """
        if self.tmux_tick is None:
            return
        try:
            self.tmux_tick()
        except Exception:  # noqa: BLE001 - a tmux tick is best-effort, never a loop failure
            return

    def _run_merge_pass(self) -> None:
        """Run the caller's one-at-a-time merge pass, best-effort.

        t-GH-462: the loop runs its own merge step each cycle — a green,
        own, unprotected delivery is merged one PR at a time — instead of a
        separate night-watch process. The pass is anonymous to the core so
        it knows only the contract and never the concrete gateway
        (ADR-DEV-012). A raising pass is journaled as ``loop.merge_failed``
        and the cycle carries on: merging is a promotion step, never a
        reason the loop cannot pick or deliver.
        """
        if self.merge_pass is None:
            return
        try:
            result = self.merge_pass()
        except Exception as error:  # noqa: BLE001 - a failed merge pass must not stop the loop
            self._emit("loop.merge_failed", {"error": str(error)})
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
        """Run the caller's split-proposal step once per cycle, best-effort.

        t-GH-755: dev-org asks for a split on its own (BOARD-R52) -- flag an
        open delivery too large for one slice with ``needs:split`` once and
        write the ``split`` proposal note -- so an issue that breaks a count
        of BOARD-R5 is stopped before it runs out of time and again. Like the
        merge pass and the blockage check, the step is anonymous to the core
        (ADR-DEV-012) and a raising step is journaled and the cycle carries
        on: proposing a split is a board question, never a reason the loop
        cannot pick or deliver.
        """
        if self.propose_splits is None:
            return
        try:
            result = self.propose_splits()
        except Exception as error:  # noqa: BLE001 - a failed proposal must not stop the loop
            self._emit("loop.split_proposal_failed", {"error": str(error)})
        else:
            self._emit("loop.split_proposal", {"flags": str(result)})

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

    def _sleep_with_tick(
        self,
        sleep: Callable[[float], None],
        total: float,
        tick_interval: float,
    ) -> None:
        """Sleep ``total`` seconds, running the ordering tick on its own cadence.

        ``TMUX-R23``/``TMUX-R22`` — the one session stays in order at least
        every 5 seconds even while the loop sleeps up to ``interval_s`` (60)
        between board looks. The tick runs at ``tick_interval`` marks through
        the sleep (never more often than ``total``), and a tick is swallowed on
        failure so a view never blocks the loop (TMUX-R28). With no tick wired,
        or a non-positive ``tick_interval`` (``--interval 0``), this is a plain
        sleep, so a loop that drives no view paces exactly as before and a
        bounded one-shot run never busy-waits.
        """
        if self.tmux_tick is None or tick_interval <= 0:
            sleep(total)
            return
        remaining = total
        while remaining > 0:
            self._tick_tmux()
            step = min(tick_interval, remaining)
            sleep(step)
            remaining -= step

    def _free_lane(self) -> str:
        """A lane name not currently in flight (``a``, ``b``, ...)."""
        index = 0
        while True:
            label = chr(ord("a") + index) if index < _LANE_LETTERS else f"lane-{index}"
            if label not in self._threads:
                return label
            index += 1

    def _start_lane(
        self, lane: str, chosen: BoardIssue, *, number: int | None, files: frozenset[str]
    ) -> None:
        """Run one delivery on its own lane, parallel to the others (t-GH-463).

        The worker runs ``deliver`` to completion on its lane thread; when it
        finishes it emits the lane's ``loop.delivered`` and releases the
        delivery's files and number from the running account, so the next
        cycle has a free lane and the overlap gate is clear (issue #335).
        """

        def worker() -> None:
            try:
                result = self.deliver(chosen)
            except Exception as error:  # noqa: BLE001 - a failed delivery stays on the board for later
                self._record_failure(chosen, error, lane=lane)
            else:
                post = self.post_delivery(result) if self.post_delivery is not None else None
                payload: dict[str, object] = {
                    "external_id": chosen.external_id,
                    "lane": lane,
                    "result": str(result),
                    "post": post,
                }
                if isinstance(result, dict):
                    pr = result.get("pr")
                    if pr is not None:
                        payload["pr"] = pr  # the loop.delivered event names the PR (t-GH-851 AC3)
                work = self._measure_work(chosen)
                if work is not None:
                    payload["work"] = work
                self._emit("loop.delivered", payload)
                # A delivery that succeeded breaks any engine failure streak
                # and any checks-broken streak (t-GH-754; t-GH-846, DEL-R64).
                self._reset_engine_health()
                self._reset_checks_streak()
            finally:
                self._release_running(number=number, files=files)
                # Free the lane so the running account and the loop's capacity
                # check both stop counting this finished delivery (t-GH-463).
                self._threads.pop(lane, None)
                # The lane is no longer in flight, so the restart-adoption probe
                # no longer needs its issue (t-GH-878).
                self._lane_issues.pop(lane, None)

        thread = threading.Thread(target=worker, name=f"dev-org-lane-{lane}", daemon=True)
        self._threads[lane] = thread
        self._lane_issues[lane] = chosen
        thread.start()

    def _join_lanes(self) -> None:
        """Wait for every in-flight lane to finish and drop it from the account."""
        for lane, thread in list(self._threads.items()):
            thread.join()
            self._threads.pop(lane, None)
            self._lane_issues.pop(lane, None)

    def _waiting_lanes(self) -> set[str]:
        """Lanes whose delivery the restart must still wait for (still writing code).

        A delivery that has passed its code-writing phase — only its local
        checks or its push left — is not waited for: the new loop adopts it
        through its durable lease and open branch/PR (t-GH-878). Without a
        ``writing_code`` probe the loop cannot tell the phases apart, so it
        treats every running lane as still writing, and only the restart bound
        then caps the wait.
        """
        if self.writing_code is None:
            return set(self._threads)
        waiting: set[str] = set()
        for lane, thread in self._threads.items():
            if not thread.is_alive():
                continue
            issue = self._lane_issues.get(lane)
            if issue is None:
                continue
            try:
                still_writing = bool(self.writing_code(issue))
            except Exception:  # noqa: BLE001 - an unreadable phase probe must not hang the restart
                still_writing = True
            if still_writing:
                waiting.add(lane)
        return waiting

    @staticmethod
    def _lane_numbers(lanes: set[str], issues: Mapping[str, BoardIssue]) -> list[int]:
        """The issue numbers of the waited lanes, in board order (t-GH-878).

        The restart names on the trace exactly which deliveries it waits for,
        as their issue numbers, so a reader at the console sees the wait
        without opening the loop's bookkeeping.
        """
        return sorted(
            (
                number
                for issue in (issues.get(lane) for lane in lanes)
                if issue is not None and (number := _issue_number(issue)) is not None
            ),
            key=int,
        )

    def _drain_restart(
        self,
        *,
        sleep: Callable[[float], None],
        poll: float,
    ) -> None:
        """Wait only for still-writing lanes, then let the new loop adopt the rest.

        A graceful restart (the loop-wide marker of ``dev-org interrupt`` or
        ``dev-org stop``) must not park an idle lane behind one long delivery,
        so instead of joining every in-flight lane it:

          - asks :attr:`writing_code` for each lane and waits only for the
            deliveries that are still writing code (the phase a restart must
            not cut — t-GH-878 AC2);
          - adopts a delivery that has passed writing (only its local checks
            or push left), leaving it to finish under the new loop, which picks
            it up through its durable lease and open branch/PR rather than
            starting it again;
          - gives up once :data:`RESTART_WAIT_S` passes even with a lane still
            writing, so no lane ever waits longer than that for the restart
            (AC3). The trace names, throughout, the deliveries it still waits
            for and since when (AC1).
        """
        if not self._threads:
            return
        since = datetime.now(UTC).isoformat()
        started = self._clock()
        deadline = started + RESTART_WAIT_S
        last_waiting: set[str] | None = None
        while self._threads:
            waiting = self._waiting_lanes()
            if not waiting:
                break
            if waiting != last_waiting:
                # The set of deliveries the restart still waits for changed (a
                # lane finished writing or was adopted); the trace names the
                # current wait and how long it has stood, so it never looks
                # like a silent idle. ``None`` forces the first write.
                self._emit(
                    "loop.restart_wait",
                    {
                        "waiting": self._lane_numbers(waiting, self._lane_issues),
                        "since": since,
                        "waited_for_s": int(self._clock() - started),
                        "requested_by": self._stop_source(),
                    },
                )
                last_waiting = waiting
            if self._clock() >= deadline:
                break
            # One bounded step toward the bound, on the lanes we still wait
            # for. Joining a thread returns as soon as that lane finishes, so a
            # delivery that stops writing is adopted without holding the full
            # poll; a run-on lane is re-probed each poll until the bound.
            lane = next(iter(waiting))
            thread = self._threads.get(lane)
            if thread is None:
                sleep(min(poll, max(0.0, deadline - self._clock())))
            else:
                thread.join(timeout=min(poll, max(0.0, deadline - self._clock())))
        # Every lane still thread-running here (if any) is adopted by the new
        # loop through its durable lease and open branch/PR; this run no longer
        # waits on it, so the restart proceeds.

    def _write_idle(self, candidates: list[BoardIssue]) -> None:
        """Write the idle line for a look that starts nothing (LOG-R7).

        The reason is the first one that holds: files shared with a
        delivery this run started, or nothing ready. ``waiting`` names the
        issues left over and ``held_by`` the started deliveries they share
        files with.
        """
        if self.log is None:
            return
        running = list(self._running_issues)
        waiting = [number for issue in candidates if (number := _issue_number(issue)) is not None]
        occupied = [files for files in self._running_files if files]
        overlapping: list[int] = []
        for issue in candidates:
            number = _issue_number(issue)
            if number is None:
                continue
            if any(files_overlap(declared_files(issue), files) for files in occupied):
                overlapping.append(number)
        if overlapping:
            self.log.idle(
                reason="files_overlap",
                waiting=overlapping,
                held_by=running,
                running=running,
            )
        else:
            self.log.idle(reason="nothing_ready", waiting=waiting, running=running)

    def _notice_edits(self, issues: list[BoardIssue]) -> None:
        """Write one ``issue.edited`` line for a change since an attempt started.

        The attempt itself is untouched: it already has the text it started
        with (BOARD-R42). An issue that left the open board is skipped here,
        because a merged delivery and a closed issue look the same from the
        open list; the delivery path owns that ending.
        """
        by_id = {issue.external_id: issue for issue in issues}
        for external_id, started in self._attempt_text.items():
            if external_id in self._reported_edits:
                continue
            current = by_id.get(external_id)
            if current is None:
                continue
            notice = edit_notice(started, current)
            if notice is None:
                continue
            self._reported_edits.add(external_id)
            self._emit("issue.edited", {"external_id": external_id, **notice})
            if self.log is not None:
                number = _issue_number(current)
                if number is not None:
                    self.log.edited(
                        issue=number,
                        change=[notice["change"]],
                        by=notice["by"],
                        next=notice["next"],
                    )

    def _emit(self, event_type: str, payload: dict[str, object]) -> None:
        """Send one loop event to the audit sink."""
        self.on_event(event_type, payload)

    def _measure_work(self, chosen: BoardIssue) -> object | None:
        """Measure one delivered PR's work for ``loop.delivered``, best-effort.

        A caller-wired ``measure_delivery`` returns the per-delivery work (a
        ``DeliveryWork``-shaped record) so the loop can record it on the
        delivered event; ``None`` when no measure is wired. The measure is a
        best-effort observation (t-GH-501): a raising measure must never fail
        or suppress the delivery, so the exception is swallowed and the event
        still fires with no ``work`` field (unknown) rather than a guessed one.
        """
        if self.measure_delivery is None:
            return None
        try:
            return self.measure_delivery(chosen)
        except Exception:  # noqa: BLE001 - a failed measure never fails the delivery (#501)
            return None


def _issue_number(issue: BoardIssue) -> int | None:
    """An issue's number, or None when the board's id is not a number."""
    try:
        return int(issue.external_id)
    except ValueError:
        return None


def failure_reason(error: Exception) -> str | None:
    """The failure's reason code, when its exception names one (t-GH-752).

    A delivery signals *why* it failed the same way :class:`DeliveryRefusedError`
    signals its diagnosis: on the exception itself. The loop's contract is
    that a failure carries a ``reason`` attribute holding a code such as
    ``engine_closed``; a failure that names none (a bare error, a refusal)
    is not one a retry would pass, so the loop treats it as permanent for
    the run. Reading the code off the exception keeps the loop unaware of
    which concrete delivery raised it (ADR-DEV-012).
    """
    reason = getattr(error, "reason", None)
    return reason if isinstance(reason, str) and reason else None


def failure_engine(error: Exception) -> str | None:
    """The engine a failed delivery ran on, when its exception names one (t-GH-754).

    Like :func:`failure_reason`, the loop reads which engine a failure belongs
    to off the exception itself — its ``engine`` attribute — so it stays
    unaware of which concrete delivery raised it (ADR-DEV-012). A failure that
    names no engine (a bare error, a refusal) cannot be counted, so it never
    drives the unhealthy-engine stop.
    """
    engine = getattr(error, "engine", None)
    return engine if isinstance(engine, str) and engine else None


def failure_failed_test(error: Exception) -> str | None:
    """The failing local-check test a delivery named, when its exception names one (t-GH-846).

    Like :func:`failure_reason`, the loop reads which local-check test failed
    off the exception itself — its ``failed_test`` attribute — so it stays
    unaware of which concrete delivery raised it (ADR-DEV-012). A failure that
    names no failing test (a bare error, a refusal) cannot be counted, so it
    never drives the checks-broken pause.
    """
    test = getattr(error, "failed_test", None)
    return test if isinstance(test, str) and test else None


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
