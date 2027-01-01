"""How the board loop accounts a failed delivery: retry, park or pause.

The methods here are mixed into :class:`BoardLoop`; they read and write its
failure counts, engine streaks and checks-broken pause (issue #1886).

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

Giving up on an issue for good is not decided here (DEL-R14): the delivery
counts failed attempts across runs, and its third failure labels the issue
``stopped``, never ``needs:human``. The board then holds the issue, so no
later run picks it (issue #5914).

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
when three different issues in a row fail the local checks the same way, the
loop writes ``loop.paused`` with the reason ``checks_broken`` and starts no
further delivery, matching the pause DEL-R46 asks for when the engine fails.
The same way is the same check and the same first error line, named in the
delivery's summary (issue #4791, issue #5428), the same check and first failing
test (``same_check_failure``, issue #5602), or the same test named in an exception's
``failed_test`` attribute. Those failures do not count against their issues
(DEL-R14): the caller's ``forgive_attempt`` gives each its attempt back.
The pause ends after
:data:`CHECKS_BROKEN_RECOVERY_S` passes or when the owner starts the loop
again. Checking that the test passes on the main branch's GitHub checks is
deliberately out of scope for this first version.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.board.loop.already_on_main import on_main_reason
from dev_org.core.board.loop.board_loop.hub_pause import refused_hub_check
from dev_org.core.board.loop.board_loop.policy import (
    CHECKS_BROKEN_AFTER,
    CHECKS_BROKEN_RECOVERY_S,
    DETERMINISTIC_FAILURE_REASONS,
    ENGINE_RECOVERY_S,
    ENGINE_UNHEALTHY_AFTER,
    PARK_AFTER_ATTEMPTS,
    RETRY_HOLD_LOOKS,
    TRANSIENT_FAILURE_REASONS,
    checks_failure_of,
    failure_engine,
    failure_failed_test,
    failure_reason,
    failure_refusal,
)
from dev_org.model.contracts.delivery_error import DeliveryRefusedError
from dev_org.model.results.attempt_count import failures_after, follow_line
from dev_org.model.results.same_check_failure import AttemptEnd, same_check_failure

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.core.board.loop.already_on_main import AlreadyOnMain
    from dev_org.core.board.loop.board_loop.hub_pause import HubPause
    from dev_org.core.board.loop.board_loop.provider_pause import ProviderPause
    from dev_org.model.board.board import BoardIssue


class FailureAccounting:
    """The board loop's failure accounting, mixed into :class:`BoardLoop`.

    The fields below are set by :class:`BoardLoop`; they are named here so
    the accounting knows their types.
    """

    already_on_main: AlreadyOnMain | None
    probe_engine: Callable[[str], bool] | None
    #: The caller's step that takes one counted failed attempt off an issue (issue #4791).
    forgive_attempt: Callable[[str], None] | None
    #: The caller's step that keeps a checks-broken pause where ``dev-org start`` reads it, or
    #: removes it when handed None (issue #5601).
    store_checks_pause: Callable[[dict[str, object] | None], None] | None
    #: Whether ``dev-org start`` has lifted the stored pause after the checks passed on main.
    checks_pause_lifted: Callable[[], bool] | None
    provider_pause: ProviderPause
    hub_pause: HubPause | None
    _clock: Callable[[], float]
    _started: set[str]
    _round: int
    _failed_attempts: dict[str, int]
    _failure_reasons: dict[str, list[str]]
    _retry_at: dict[str, int]
    _engine_streak: dict[str, int]
    _engine_resumes_at: dict[str, float]
    _checks_streak: dict[str, int]
    _checks_last_issue: dict[str, str]
    _checks_streak_issues: list[str]
    _checks_ends: list[AttemptEnd]
    _checks_paused_until: float | None
    _checks_blocking_test: str | None

    def _emit(self, event_type: str, payload: dict[str, object]) -> None:
        raise NotImplementedError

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
        """Account for one failed delivery; a refusal on a hub check pauses the loop instead (issue #5847)."""
        if not self._pause_on_hub_check(chosen, error):
            self._count_failure(chosen, error, lane=lane)

    def _count_failure(self, chosen: BoardIssue, error: Exception, *, lane: str | None) -> None:
        """Count one failed delivery against its issue: retry a transient one, park the rest.

        Shared by the synchronous :meth:`run_once` cycle and the parallel lane
        worker, so a failure is accounted once and the same way wherever it
        happened. The failure is journaled as ``loop.failed`` exactly as
        before. Then the failure's reason code (t-GH-752, t-GH-753) decides
        what the issue may do next this run:
          - a transient reason — the engine's channel closed, a timeout, no
            change — releases the issue from ``_started`` for one retry after
            :data:`RETRY_HOLD_LOOKS` looks; a second failure parks it;
          - a reason a retry would only repeat — the message table, a failed
            verification, an issue another worker already started — parks the
            issue for this run at once with a ``loop.parked`` event naming the
            reason;
          - anything else (no reason, a refusal at the prepare step) stays in
            ``_started``, and each look names it parked (issue #1213).
        Parking always keeps the issue in ``_started``, so it is never picked
        again in this run; only a fresh run may try it again. ``lane`` names
        the delivery's lane on both events when the failure came from a lane.
        """
        payload: dict[str, object] = self._failure_payload(chosen.external_id, error)
        if lane is not None:
            payload["lane"] = lane
        self._emit("loop.failed", payload)
        self._pause_on_refusal(error)
        # Work already on main parks the issue at once (issue #1801).
        reason = on_main_reason(self.already_on_main, chosen, error) or failure_reason(error)
        count = failures_after(self._failed_attempts.get(chosen.external_id, 0), reason)
        self._failed_attempts[chosen.external_id] = count
        if reason is not None:
            self._failure_reasons.setdefault(chosen.external_id, []).append(reason)
        if reason in DETERMINISTIC_FAILURE_REASONS:
            # A retry would only repeat it: park at once, kept in ``_started``.
            self._park(chosen, count, lane)
        elif reason in TRANSIENT_FAILURE_REASONS and count < PARK_AFTER_ATTEMPTS:
            # The one retry: release and hold it a few looks (DEL-R14).
            self._emit("loop.retry", {"external_id": chosen.external_id, "line": follow_line(count)})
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

    def _pause_on_hub_check(self, chosen: BoardIssue, error: Exception) -> bool:
        """Pause the loop on a hub check the attempt was refused on, and give the issue back (DEL-R49).

        The hub lacks it for every issue alike, so the issue is neither
        refused nor charged an attempt: it waits for the pause to end
        (issue #5847). Without a hub pause the failure is counted as before.
        """
        missing = refused_hub_check(error)
        if missing is None or self.hub_pause is None:
            return False
        self.hub_pause.refused(missing, self._emit)
        self._started.discard(chosen.external_id)
        return True

    def _pause_on_refusal(self, error: Exception) -> None:
        """Pause every pick when the provider refused credit or the key (DEL-R20, issue #5443).

        The attempt ended as stopped, so its issue keeps its attempts: the
        reason ``stopped`` is one the count never adds.
        """
        refusal = failure_refusal(error)
        if refusal is not None:
            self.provider_pause.refused(refusal, self._emit)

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
            self._keep_only_streak(checks_test)
            self._account_checks_broken(chosen, checks_test)
        else:
            self._reset_checks_streak()

    def _account_delivered_checks(self, chosen: BoardIssue, result: object) -> None:
        """Count a delivery whose local checks failed toward the pause, or break the streak.

        A delivery whose local checks fail still opens a draft and returns its
        summary, which names the failed check, its tests (issue #4791) and its
        first error line (issue #5428). The same check failing with the same
        first error line, or on the same first test (``same_check_failure``,
        issue #5602), on different issues in a row pauses the loop; a delivery
        whose checks passed breaks the streak.
        """
        failure = checks_failure_of(result)
        if failure is None:
            self._reset_checks_streak()
            return
        self._keep_only_streak(failure.name)
        self._checks_ends.append(AttemptEnd(chosen.external_id, failure.check, failure.tests, failure.error))
        found = same_check_failure(self._checks_ends)
        if found is None:
            self._account_checks_broken(chosen, failure.name, failure.named())
            return
        self._checks_streak_issues[:] = found.issues
        self._pause_on_broken_checks(chosen, failure.name, failure.named())

    def _keep_only_streak(self, key: str) -> None:
        """Clear every streak but ``key``'s, so the pause needs one failure back to back."""
        if key not in self._checks_streak:
            self._clear_checks_counts()

    def _account_checks_broken(
        self, chosen: BoardIssue, failed_test: str, named: dict[str, object] | None = None
    ) -> None:
        """Count one local-check failure toward the checks-broken pause (t-GH-846, issue #4791).

        A delivery that failed the local checks the way ``failed_test`` names
        adds to that streak, unless the same issue just reported it (a single
        issue retried after its own failure is not a second *different* issue,
        DEL-R64). At :data:`CHECKS_BROKEN_AFTER` the loop pauses: it writes
        ``loop.paused`` with the reason ``checks_broken``, the failure's name
        and ``named`` (the check and its tests), and starts no further
        delivery. The counted attempts do not count against their issues
        (DEL-R14): :meth:`_forgive` gives each issue its attempt back.
        """
        if self._checks_last_issue.get(failed_test) == chosen.external_id:
            # The same issue retried its own failure; not a second issue.
            self._checks_streak[failed_test] = 1
            self._checks_streak_issues[:] = [chosen.external_id]
            return
        streak = self._checks_streak.get(failed_test, 0) + 1
        self._checks_streak[failed_test] = streak
        self._checks_last_issue[failed_test] = chosen.external_id
        self._checks_streak_issues.append(chosen.external_id)
        if streak >= CHECKS_BROKEN_AFTER:
            self._pause_on_broken_checks(chosen, failed_test, named or {})

    def _pause_on_broken_checks(self, chosen: BoardIssue, failed_test: str, named: dict[str, object]) -> None:
        """Write ``LOOP PAUSED`` for broken checks, as DEL-R46 does for a failing engine.

        The pause lifts after CHECKS_BROKEN_RECOVERY_S or when the owner
        starts the loop again. A delivery that was already running when the
        loop paused, and fails the same way, gets its own attempt back and
        writes no second record.
        """
        if self._checks_paused_until is not None:
            self._forgive([chosen.external_id])
            return
        until = self._clock() + CHECKS_BROKEN_RECOVERY_S
        self._forgive(self._checks_streak_issues)
        paused: dict[str, object] = {
            "reason": "checks_broken",
            "test": failed_test,
            **named,
            "issues": list(self._checks_streak_issues),
            "resumes": until,
        }
        # Stored before the pause shows: a look on another thread reads a missing file as lifted.
        if self.store_checks_pause is not None:
            self.store_checks_pause(paused)
        self._checks_blocking_test = failed_test
        self._checks_paused_until = until
        self._emit("loop.paused", paused)

    def _forgive(self, issues: Sequence[str]) -> None:
        """Give each of ``issues`` back the attempt it spent on broken checks (DEL-R14).

        ``forgive_attempt`` is the caller's step over the attempt ledger; it
        never raises, because a ledger that cannot be written changes nothing.
        """
        if self.forgive_attempt is None:
            return
        for issue in issues:
            self.forgive_attempt(issue)

    def _reset_checks_streak(self) -> None:
        """A delivery that did not fail the local checks breaks the checks streak.

        The streak is consecutive (t-GH-846, DEL-R64): one delivery that
        succeeded, or that failed for a different or unnamed test, breaks the
        run, so the pause needs the same failing test's failures back to back.
        Called on every successful delivery and on every failure that is not
        the local checks naming the test being counted.
        """
        self._clear_checks_counts()
        self._checks_ends.clear()

    def _clear_checks_counts(self) -> None:
        """Forget the counted streak, but not how the latest attempts ended."""
        self._checks_streak.clear()
        self._checks_last_issue.clear()
        self._checks_streak_issues.clear()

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
        if self._lifted_by_start():
            self._lift_checks_pause("dev-org start")
            return None
        if self._clock() >= until:
            self._lift_checks_pause("wait_over")
            return None
        return self._checks_blocking_test

    def _lifted_by_start(self) -> bool:
        """Whether ``dev-org start`` lifted the stored pause after the checks passed on main (DEL-R9)."""
        return self.checks_pause_lifted is not None and self.checks_pause_lifted()

    def _lift_checks_pause(self, by: str) -> None:
        """End the checks-broken pause and write ``loop.resumed``; ``by`` names what ended it."""
        test, until = self._checks_blocking_test, self._checks_paused_until or 0.0
        paused_s = max(0, int(self._clock() - (until - CHECKS_BROKEN_RECOVERY_S)))
        self._checks_paused_until = None
        self._checks_blocking_test = None
        self._reset_checks_streak()
        if self.store_checks_pause is not None:
            self.store_checks_pause(None)
        self._emit("loop.resumed", {"paused_s": paused_s, "by": by, "reason": "checks_broken", "test": test})
