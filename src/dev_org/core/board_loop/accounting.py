"""How the board loop accounts a failed delivery: retry, park or pause.

The methods here are mixed into :class:`BoardLoop`; they read and write its
failure counts, engine streaks and checks-broken pause (issue #1886).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.already_on_main import on_main_reason
from dev_org.core.attempt_count import failures_after, follow_line
from dev_org.core.board_loop.policy import (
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
from dev_org.core.delivery import DeliveryRefusedError

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.already_on_main import AlreadyOnMain
    from dev_org.core.board import BoardIssue


class FailureAccounting:
    """The board loop's failure accounting, mixed into :class:`BoardLoop`.

    The fields below are set by :class:`BoardLoop`; they are named here so
    the accounting knows their types.
    """

    already_on_main: AlreadyOnMain | None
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
        """Account for one failed delivery: retry a transient one, park the rest.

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
