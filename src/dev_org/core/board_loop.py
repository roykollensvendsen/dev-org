"""Board loop: periodically pick a clear eligible issue and deliver it.

Implements the loop part of issue #104: dev-org picks work from the board by
itself instead of waiting for someone to run ``deliver --issue N`` by hand.
Selection rules live in ``board.py``; this service owns the rhythm — fetch
the open issues, choose one, deliver it, wait, repeat — and the safety: one
delivery at a time, and never two starts for the same issue.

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
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.board import (
    AttemptText,
    BoardIssue,
    declared_files,
    edit_notice,
    files_overlap,
    held_reason,
    pick,
)
from dev_org.core.board_states import BoardUnreadableError, BoardWriteError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from dev_org.core.log import LoopLog

#: How long to wait between iterations when the board is fetched again.
DEFAULT_INTERVAL_S = 60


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


class BoardLoop:
    """Pick one clear eligible issue and deliver it, one at a time.

    ``fetch`` returns the open issues as the selector sees them; ``deliver``
    runs one delivery for a chosen issue; ``select`` picks among the eligible
    candidates (defaults to ``board.select``). ``on_event`` receives a loop
    event as ``(event_type, payload)`` for the audit trail, so every choice
    and result is auditable.
    """

    def __init__(  # noqa: PLR0913 - fetch/deliver/select/on_event/stop/reconcile/log: distinct, caller-owned inputs
        self,
        *,
        fetch: Callable[[], list[BoardIssue]],
        deliver: Callable[[BoardIssue], object],
        select_fn: Callable[..., BoardIssue | None] = pick,
        on_event: Callable[[str, dict[str, object]], None] | None = None,
        stop_requested: Callable[[], bool] | None = None,
        reconcile: Callable[[bool], list[object]] | None = None,
        log: LoopLog | None = None,
        keep_board: Callable[[list[BoardIssue]], None] | None = None,
        held_issues: Callable[[], Mapping[str, str]] | None = None,
        check_checkout: Callable[[], CheckoutStatus | None] | None = None,
        skip_reason: Callable[[BoardIssue, list[BoardIssue]], str | None] | None = None,
    ) -> None:
        """Bind the loop to its fetch, selection, delivery, and event sink.

        ``stop_requested`` is the cross-process half of a graceful stop: a
        callable the loop polls at each cycle boundary (the loop-wide
        ``dev-org interrupt`` stores its request there). The in-process half
        is ``request_stop``, called directly (by a signal handler or a test).
        The loop stops BETWEEN cycles and never cuts a running delivery.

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

        ``skip_reason`` is the audit-tail contract (issue #444, AC1): a
        callable that says, for each open issue the selection will not pick,
        why it waits, or None when it is clear. When given, the loop emits a
        ``loop.skipped`` event naming the issue and that reason before the
        pick, so the full event trail — every ``loop.picked``, every
        ``loop.skipped`` with its reason, every ``loop.delivered`` — is
        auditable. The caller wires it to the same readiness function its
        ``select_fn`` uses (the CLI and the constructed-backlog runner pass
        the slice reasons); it is optional so an embedder that only needs the
        selection keeps the old surface.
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
        self.skip_reason = skip_reason
        #: The issues whose deliveries this run started, in step with
        #: ``_running_files``: the loop's best account of what is in flight.
        self._running_issues: list[int] = []
        #: Issues this run has already started; they are never re-picked.
        self._started: set[str] = set()
        #: Declared files of the started deliveries, one frozenset per issue.
        #: The selection skips candidates whose expected files overlap one of
        #: these, so two deliveries never touch the same file concurrently
        #: (issue #335, interference gate).
        self._running_files: list[frozenset[str]] = []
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
        self._round = 0
        self._stop_requested = False
        self._remote_stop = stop_requested if stop_requested is not None else _never_stop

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

    @property
    def requested_stop(self) -> bool:
        """Whether a graceful stop has been requested, in this process or from the loop-wide surface."""
        return self._stop_requested or self._remote_stop()

    def _stopping(self) -> bool:
        """Whether the loop should stop at the next boundary."""
        return self.requested_stop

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

    def _filter_held(self, candidates: list[BoardIssue]) -> list[BoardIssue] | None:
        """Skip every candidate a live delivery session holds; None on unreadable.

        A candidate held by a live session (issue #406) is skipped before the
        pick, with a ``loop.skipped`` event whose reason names its session so
        the hold is visible in the flow. When the held-issue source cannot be
        read, the look fails closed (None) rather than risk a second owner.
        """
        held = self._held()
        if held is None:
            return None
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

    def run_once(self) -> BoardIssue | None:  # noqa: C901 - one pass, many independent gates
        """One pass: fetch, choose, deliver. Returns the chosen issue or None.

        An issue already started this run is left for the selection to skip,
        so a delivery that left no branch or PR behind is not re-started in a
        tight loop. ``None`` means no clear eligible issue right now; the
        caller decides whether to wait and re-fetch.
        """
        issues = self.fetch()
        if not self._keep_board(issues):
            return None
        self._notice_edits(issues)
        self._round += 1
        for issue in issues:
            if issue.external_id not in self._first_seen:
                self._first_seen[issue.external_id] = self._round
        age = {
            external_id: self._round - first_round for external_id, first_round in self._first_seen.items()
        }
        candidates = [issue for issue in issues if issue.external_id not in self._started]
        # A live delivery session already owns some issues (issue #406): before
        # a pick the loop must not start a second owner, so each held candidate
        # is skipped with a reason naming its session. An unreadable held-issue
        # source fails the look closed, exactly like an unreadable board.
        held_filtered = self._filter_held(candidates)
        if held_filtered is None:
            return None
        candidates = held_filtered

        self._report_skips(candidates, issues)

        def report_skip(issue: BoardIssue, reason: str) -> None:
            self._emit(
                "loop.skipped",
                {"external_id": issue.external_id, "title": issue.title, "reason": reason},
            )

        chosen = self.select_fn(candidates, running_files=self._running_files, age=age, on_skip=report_skip)
        if chosen is None:
            self._write_idle(candidates)
            self._emit("loop.no_eligible", {"open": [i.external_id for i in candidates]})
            return None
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
        self._emit(
            "loop.picked",
            {"external_id": chosen.external_id, "title": chosen.title},
        )
        try:
            result = self.deliver(chosen)
        except Exception as error:  # a failed delivery stays on the board for later
            self._emit("loop.failed", {"external_id": chosen.external_id, "error": str(error)})
            raise
        else:
            self._emit("loop.delivered", {"external_id": chosen.external_id, "result": str(result)})
        finally:
            # The delivery is no longer in flight once deliver() has returned
            # (the runner is synchronous: a PR is open, or the attempt failed),
            # so its declared files stop holding the interference gate. Keep
            # the list to live deliveries only, or a long-running loop
            # accumulates every issue it has ever delivered (issue #335 gate)
            # and skips any overlapping candidate forever (Dec 2026: the watch
            # sat in loop.no_eligible because old deliveries still "ran").
            self._running_files = [other for other in self._running_files if other != files]
            if number is not None:
                self._running_issues = [n for n in self._running_issues if n != number]
        return chosen

    def run_look(self, *, advance: Callable[[], None] | None = None) -> BoardIssue | None:
        """One look (GEN-R44, CLI-R39): advance what is in flight, then pick one.

        ``advance`` is the caller's step that moves every in-flight
        delivery as far as the clock allows — play what is due, finish
        what ended, merge what is green — before any new work is chosen.
        It runs first so a look never starts new work over work that is
        still moving. Then :meth:`run_once` picks and starts one clear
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
        dry_run: bool = False,
    ) -> int:
        """Run the loop and return how many deliveries were started.

        Each cycle fetches the board, chooses one eligible issue, and
        delivers it; between cycles the loop sleeps ``interval_s`` and
        re-fetches, so work that appears later is picked up. ``max_cycles``
        bounds the run for tests and one-shot invocations; ``None`` runs
        until interrupted. ``sleep`` and ``interval_s`` pace the periodic
        re-fetch and are injectable so tests run without real waiting.

        ``dry_run`` is the startup-reconcile mode (t-GH-255): before the
        first cycle the loop runs its ``reconcile`` hook with the dry-run
        flag, so the leftover state is listed without being changed; it also
        skips starting real deliveries, so nothing is delivered at all.
        """
        self._refuse_stale_checkout()
        if self.reconcile is not None:
            self.reconcile(dry_run)
        if self.log is not None and not dry_run:
            self.log.recover()
            self.log.started(
                interval_s=int(interval_s),
                running_at_once=1,
                started_by="dev-org",
            )
        deliveries = 0
        cycles = 0
        try:
            while (max_cycles is None or cycles < max_cycles) and not self._stopping():
                cycles += 1
                if self.run_once() is not None:
                    deliveries += 1
                # Stop between cycles: the delivery that just ran finished (or was
                # checkpointed by its engine) before the loop stops; the request
                # that arrived while it ran is recorded here as a request, not as
                # a termination of the delivery (issue #225).
                if self._stopping():
                    self._emit("loop.stopping", {"deliveries": deliveries, "cycles": cycles})
                    break
                # Pace the periodic re-fetch, except after the last bounded cycle.
                if max_cycles is None or cycles < max_cycles:
                    sleep(interval_s)
        finally:
            if self.log is not None and not dry_run:
                self.log.stopped(reason="operator", runs_on=self.log.running_issues)
        return deliveries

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

    def _report_skips(self, candidates: list[BoardIssue], issues: list[BoardIssue]) -> None:
        """Report every candidate the selection will not pick, with its reason.

        Issue #444 AC1: the event trail names the hold instead of dropping it
        silently, so the loop's whole choice is auditable. Only a candidate
        the caller's ``skip_reason`` readiness function says must wait is
        skipped here; a clear candidate is picked or interference-skipped
        below by the selection.
        """
        if self.skip_reason is None:
            return
        for issue in candidates:
            reason = self.skip_reason(issue, issues)
            if reason is not None:
                self._emit(
                    "loop.skipped",
                    {"external_id": issue.external_id, "title": issue.title, "reason": reason},
                )


def _issue_number(issue: BoardIssue) -> int | None:
    """An issue's number, or None when the board's id is not a number."""
    try:
        return int(issue.external_id)
    except ValueError:
        return None


def _no_event(event_type: str, payload: dict[str, object]) -> None:
    """Discard loop events when the caller supplied no audit sink."""
    del event_type, payload


def _never_stop() -> bool:
    """The default stop_requested: no cross-process stop request is pending."""
    return False


__all__ = ["DEFAULT_INTERVAL_S", "BoardLoop", "CheckoutStaleError", "CheckoutStatus"]
