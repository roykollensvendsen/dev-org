"""How the board loop runs its lanes, drains them and restarts (issue #1936).

The methods here are mixed into :class:`BoardLoop`. A delivery runs on its
own lane. The loop starts a second delivery in parallel while the first is
still in flight as soon as the board holds a second eligible issue whose
expected files do not overlap the running one (DEL-R15, issue #335's
interference gate). The ``loop.picked`` and ``loop.delivered`` events name
the lane that started each delivery. A graceful restart waits only for the
lanes still writing code and lets the new loop adopt the rest (t-GH-878).
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop.delivered import pull_request_facts
from dev_org.core.board.loop.board_loop.selection import issue_number
from dev_org.core.board.loop.board_loop.silent_lanes import join_watching
from dev_org.core.board.loop.limits import Places, lanes_for
from dev_org.model.board.board_files import declared_files, files_overlap

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping

    from dev_org.core.board.loop.board_loop.engine_lanes import EngineLanes
    from dev_org.core.board.loop.board_loop.hub_pause import HubPause
    from dev_org.core.board.loop.board_loop.provider_pause import ProviderPause
    from dev_org.core.board.loop.board_loop.silent_lanes import SilenceWatch
    from dev_org.core.observe.log.log import LoopLog
    from dev_org.model.board.board import BoardIssue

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
RESTART_DRAIN_POLL_S = 5

#: How many letter lane names the loop can form (``a``..``z``) before falling
#: back to numbered ``lane-<n>`` names (t-GH-463). Two lanes never need it,
#: but a larger ``max_concurrent`` in a configurable future stays unambiguous.
_LANE_LETTERS = 26


class LaneRunner:
    """The board loop's lanes, drain and restart, mixed into :class:`BoardLoop`.

    The fields below are set by :class:`BoardLoop`; they are named here so
    the lanes know their types.
    """

    deliver: Callable[[BoardIssue], object]
    log: LoopLog | None
    max_concurrent: int
    places: Callable[[], Places] | None
    post_delivery: Callable[[object], object] | None
    measure_delivery: Callable[[BoardIssue], object] | None
    writing_code: Callable[[BoardIssue], bool] | None
    on_draining: Callable[[list[BoardIssue], list[str]], None] | None
    held_lanes: Callable[[], Collection[str]] | None
    engine_lanes: EngineLanes | None
    silence_watch: SilenceWatch | None
    _look_lanes: EngineLanes | None
    _lane_engines: dict[str, str]
    _handing_off: bool
    _clock: Callable[[], float]
    _threads: dict[str, threading.Thread]
    _freed_at: dict[str, float]
    _last_look: float
    _lane_issues: dict[str, BoardIssue]
    _running_files: list[frozenset[str]]
    _running_issues: list[int]
    _engine_resumes_at: dict[str, float]
    hub_pause: HubPause | None
    provider_pause: ProviderPause
    _checks_paused_until: float | None

    if TYPE_CHECKING:
        # Defined by BoardLoop and its other mixins; declared for the type
        # checker only, so no stub here can shadow the real method.
        def _emit(self, event_type: str, payload: dict[str, object]) -> None: ...
        def _stopping(self) -> bool: ...
        def _stop_source(self) -> str: ...
        def _record_pick(
            self, chosen: BoardIssue, *, lane: str | None = None, model: str | None = None
        ) -> tuple[int | None, frozenset[str]]: ...
        def _record_failure(
            self, chosen: BoardIssue, error: Exception, *, lane: str | None = None
        ) -> None: ...
        def _reset_engine_health(self) -> None: ...
        def _account_delivered_checks(self, chosen: BoardIssue, result: object) -> None: ...
        def _spend_releases(self, chosen: BoardIssue, result: object) -> None: ...
        def _held(self) -> Mapping[str, str] | None: ...
        def _end_rework(self, chosen: BoardIssue, result: object) -> None: ...

    def _can_fill_lane(self) -> bool:
        """A lane is free and no stop, engine stop or checks pause came up meanwhile.

        The deliveries a draining loop beside this one still finishes take
        lanes too (issue #2495), so the two loops together never run more
        than the configured number at once.
        """
        busy = len(self._threads) + self._draining_busy()
        return busy < self._lanes() and not self._paused() and not self._stopping()

    def _groom_lane_block(self) -> str:
        """Why the idle groom may not run now, or "" when it may (issue #3628).

        A groom proposal is one short engine call that takes no lane letter
        and no working copy, so the lanes a draining loop still finishes after
        a restart do not hold it back. Only this loop's own full lanes do,
        and a stop or a pause, each named as it is.
        """
        if self._stopping():
            return "the loop is stopping"
        if self._paused():
            return "an engine stop or a checks pause holds every start"
        if len(self._threads) >= self._lanes():
            return f"all {self._lanes()} lanes run a delivery"
        return ""

    def _paused(self) -> bool:
        """An engine stop, a checks pause or a hub pause holds every start.

        A hub pause an attempt's refusal opened in this look holds the next
        lane too, so no second issue meets the same gap (issue #5847).
        A provider refusal a lane met while this look read the board holds
        the start as well: the look's own check came before it (issue #5949).
        """
        if self.hub_pause is not None and self.hub_pause.is_open:
            return True
        if self.provider_pause.is_open:
            return True
        return bool(self._engine_resumes_at) or self._checks_paused_until is not None

    def _draining_busy(self) -> int:
        """How many lanes a draining loop beside this one still fills (issue #2495).

        The count is the larger of its announced lanes and the held issues
        this loop is not running itself, so an entry written without lanes
        still counts. An unreadable hand-off fills every lane: a quiet round
        costs less than running past the cap.
        """
        held = self._held()
        if held is None:
            return self._lanes()
        mine = {issue.external_id for issue in self._lane_issues.values()}
        others = len(set(held) - mine)
        return max(others, len(self._draining_lanes()))

    def _draining_lanes(self) -> frozenset[str]:
        """The lane letters a draining loop still holds; empty when none."""
        return frozenset() if self.held_lanes is None else frozenset(self.held_lanes())

    def _lanes(self) -> int:
        return lanes_for(None if self.places is None else self.places(), self.max_concurrent)

    def _drain_handing_off(self) -> None:
        """Name the running issues and lanes, re-name them as each finishes, then clear them.

        A delivery the draining loop finishes frees its lane for the fresh
        loop in the next round (issue #2495), not only when the last one ends.
        """
        self._handing_off = True
        self._announce_draining()
        self._join_lanes()
        self._handing_off = False
        if self.on_draining is not None:
            self.on_draining([], [])

    def _announce_draining(self) -> None:
        if self.on_draining is not None:
            running = dict(self._lane_issues)
            self.on_draining(list(running.values()), list(running))

    def _start_picked(self, chosen: BoardIssue) -> None:
        lane, model = self._free_lane(), None
        if self.engine_lanes is not None:  # the lane counts against its engine (issue #2498)
            # The start asks the gate afresh, not the look's copy (issue #4053).
            engine = self.engine_lanes.assign(chosen, self._lane_engines.values())
            if engine is None:  # a lane closed during the look: start nothing more this look
                self._refuse_closed_lane(chosen)
                return
            self._lane_engines[lane] = engine
            model = self.engine_lanes.model_for(chosen, self.engine_lanes.engine_of(engine))
        self._note_lane_filled(lane)
        number, files = self._record_pick(chosen, lane=lane, model=model)
        self._start_lane(lane, chosen, number=number, files=files)

    def _refuse_closed_lane(self, chosen: BoardIssue) -> None:
        """Start nothing for ``chosen``: its engine's gate closed after the look asked it (issue #4053).

        The rest of the look sees every engine closed, so it asks no gate
        again; the next look asks each one afresh.
        """
        if self._look_lanes is not None:
            self._look_lanes = self._look_lanes.closed()
        reason = "the engine closed its lane after this look weighed the issue"
        self._emit(
            "loop.skipped", {"external_id": chosen.external_id, "title": chosen.title, "reason": reason}
        )

    def _note_lane_filled(self, lane: str) -> None:
        """Trace how long this lane stood free before the fill (issue #2542)."""
        freed_at = self._freed_at.pop(lane, None)
        if freed_at is not None:
            free_s = round(self._clock() - freed_at, 3)
            self._emit("lane.filled", {"lane": lane, "free_s": free_s})

    def _look_due(self, max_gap_s: float) -> bool:
        """A lane can be filled, and one freed since the last look began or that look is old.

        Asked every few seconds, so the cheap questions come first: whether
        a lane can be filled reads the machine and the draining loop's list.
        An old look is due even when the machine or a draining loop seems to
        hold the lanes: the look then writes why it fills none, where the
        watch used to stay silent for minutes (issue #3174).
        """
        freed = any(at > self._last_look for at in list(self._freed_at.values()))
        overdue = self._clock() - self._last_look >= max_gap_s
        if not freed and not overdue:
            return False
        if len(self._threads) >= self.max_concurrent:
            return False
        if overdue:
            return not self._paused() and not self._stopping()
        return self._can_fill_lane()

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

    def _free_lane(self) -> str:
        """A lane name not in flight here nor held by a draining loop (``a``, ``b``, ...)."""
        taken = set(self._threads) | self._draining_lanes()
        index = 0
        while True:
            label = chr(ord("a") + index) if index < _LANE_LETTERS else f"lane-{index}"
            if label not in taken:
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
            result: object = None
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
                payload |= pull_request_facts(result)  # the event names the PR (t-GH-851 AC3)
                work = self._measure_work(chosen)
                if work is not None:
                    payload["work"] = work
                self._emit("loop.delivered", payload)
                self._spend_releases(chosen, result)  # issue #4067
                # A delivery that succeeded breaks any engine failure streak; its
                # local checks add to or break the checks-broken streak (issue #4791).
                self._reset_engine_health()
                self._account_delivered_checks(chosen, result)
            finally:
                self._release_running(number=number, files=files)
                # A released rework that ended red is taken back (issue #3679).
                self._end_rework(chosen, result)
                # The lane stands free from now; noted before it can be filled again (issue #2542).
                self._freed_at[lane] = self._clock()
                # Free the lane so the running account and the loop's capacity
                # check both stop counting this finished delivery (t-GH-463).
                self._threads.pop(lane, None)
                # The lane is no longer in flight, so the restart-adoption probe
                # no longer needs its issue (t-GH-878).
                self._lane_issues.pop(lane, None)
                self._lane_engines.pop(lane, None)
                if self._handing_off and self._lane_issues:
                    # A draining loop frees this lane for the fresh loop now (issue #2495);
                    # the last lane's release is the drain's own closing call.
                    self._announce_draining()

        thread = threading.Thread(target=worker, name=f"dev-org-lane-{lane}", daemon=True)
        self._threads[lane] = thread
        self._lane_issues[lane] = chosen
        thread.start()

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

    def _join_lanes(self) -> None:
        """Wait for every in-flight lane to finish and drop it from the account.

        With a silence watch, a delivery silent past its limit is ended as
        ``attempt.stalled`` and let go, so a draining loop exits (issue #5159).
        """
        watch = self.silence_watch
        if watch is not None:
            join_watching(self._threads, self._lane_issues, watch, emit=self._emit)
            return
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
                if issue is not None and (number := issue_number(issue)) is not None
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

        A graceful restart with no hand-off joins no lane outright; it:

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
        waiting = [number for issue in candidates if (number := issue_number(issue)) is not None]
        overlapping = overlapping_issues(candidates, self._running_files)
        if overlapping:
            self.log.idle(
                reason="files_overlap",
                waiting=overlapping,
                held_by=running,
                running=running,
            )
        else:
            self.log.idle(reason="nothing_ready", waiting=waiting, running=running)


def _overlaps(issue: BoardIssue, occupied: list[frozenset[str]]) -> bool:
    """Whether the issue's declared files share a path with any running delivery."""
    declared = declared_files(issue)
    return any(files_overlap(declared, files) for files in occupied)


def overlapping_issues(
    candidates: Iterable[BoardIssue], running_files: Iterable[frozenset[str]]
) -> list[int]:
    """The numbers of the candidates whose declared files overlap a running delivery's files.

    A candidate without a number is skipped, and a delivery with no files
    holds nothing, so it cannot block a candidate.
    """
    occupied = [files for files in running_files if files]
    overlapping: list[int] = []
    for issue in candidates:
        number = issue_number(issue)
        if number is not None and _overlaps(issue, occupied):
            overlapping.append(number)
    return overlapping


__all__ = ["RESTART_DRAIN_POLL_S", "RESTART_WAIT_S", "LaneRunner", "overlapping_issues"]
