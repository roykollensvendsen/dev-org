"""The board loop's failure policy: which failures retry, park or pause.

The thresholds and the helpers that read a failure's reason, engine and
failing test, shared by the loop and its failure accounting (issue #1886),
and the failed local check a delivery's own summary names (issue #4791).
"""

from __future__ import annotations

from dataclasses import dataclass

from dev_org.core.board.loop.already_on_main import ON_MAIN
from dev_org.core.board.loop.board_loop.provider_pause import ProviderRefusal
from dev_org.model.contracts.delivery_error import ENVIRONMENT_FAULT

#: The failure reasons a retry can pass on the next try (t-GH-752): the
#: engine's channel closed, the attempt ran out of time, the engine made no
#: change, or the push failed (issue #1359). A failure carrying any other (or no) reason is permanent for
#: this run and is never re-picked here; :data:`DETERMINISTIC_FAILURE_REASONS`
#: park with a named ``loop.parked`` at once (t-GH-753), and the rest stay
#: parked in ``_started`` with no park event, exactly as before.
TRANSIENT_FAILURE_REASONS = frozenset({"engine_closed", "timeout", "no_change", "push_failed"})

#: The failure reasons a retry would only repeat (t-GH-753): a commit
#: message the message rules refuse, a result that cannot be verified, or an
#: issue another worker already started. A failure with one of these parks
#: the issue for the run at once with a ``loop.parked`` event naming the
#: reason — each try spends the attempt and fails the same way, so the fix
#: is a corrected issue or a rule change, never another retry. The issue
#: stays in ``_started``, so it is never picked again in this run.
#: A tool missing on this machine (issue #3230) parks too: the same machine
#: would fail the same way, and the fault is the machine's, not the engine's.
DETERMINISTIC_FAILURE_REASONS = frozenset(
    {"message_table", "verify_failed", "already_started", ON_MAIN, ENVIRONMENT_FAULT}
)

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
#: local checks failed the same way for 13 deliveries in a row. Three, as
#: issue #4791 asks, so two issues that share a flaky test do not pause it.
CHECKS_BROKEN_AFTER = 3

#: How long the loop stays paused after three deliveries failed the local checks
#: with the same failing test (t-GH-846, DEL-R64): 30 minutes, matching the
#: engine's recovery wait (DEL-R46). A paused loop costs the queue nothing
#: extra, so the wait lets a broken check get fixed before the loop spends
#: another delivery on it; the owner starts it again sooner by restarting.
CHECKS_BROKEN_RECOVERY_S = 60 * 30


def failure_reason(error: Exception) -> str | None:
    """The failure's reason code, when its exception names one (t-GH-752).

    A delivery signals *why* it failed the same way
    :class:`~dev_org.model.contracts.delivery_error.DeliveryRefusedError` signals its
    diagnosis: on the exception itself. The loop's contract is
    that a failure carries a ``reason`` attribute holding a code such as
    ``engine_closed``; a failure that names none (a bare error, a refusal)
    is not one a retry would pass, so the loop treats it as permanent for
    the run. Reading the code off the exception keeps the loop unaware of
    which concrete delivery raised it (ADR-DEV-012).
    """
    reason = getattr(error, "reason", None)
    return reason if isinstance(reason, str) and reason else None


def failure_hub_check(error: Exception) -> str | None:
    """The hub check a refused attempt failed, as its ``hub_check`` attribute (DEL-R49, issue #5847).

    Such a check belongs to the hub, never to the issue, so the loop pauses
    on it and charges the issue nothing. A check that belongs to one issue,
    such as files another issue holds, names none and stays the issue's own.
    """
    check = getattr(error, "hub_check", None)
    return check if isinstance(check, str) and check else None


def failure_refusal(error: Exception) -> ProviderRefusal | None:
    """The provider's refusal a stopped delivery carries, as its ``refusal`` attribute (DEL-R20)."""
    refusal = getattr(error, "refusal", None)
    return refusal if isinstance(refusal, ProviderRefusal) else None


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


@dataclass(frozen=True)
class ChecksFailure:
    """The local check that failed, its tests and first error line, as DEL-R63 records them.

    ``error`` is the check's first error line (issue #5428); it is empty when
    the summary named none, as an older delivery's does.
    """

    check: str
    tests: tuple[str, ...]
    error: str = ""

    @property
    def name(self) -> str:
        """One line naming the check and how it failed, the key two failures are compared by.

        Two failures are the same when the check and its first error line match
        (issue #5428); without an error line the check's tests stand in for it.
        """
        if self.error:
            return f"{self.check}: {self.error}"
        return f"{self.check}: {', '.join(self.tests)}" if self.tests else self.check

    def named(self) -> dict[str, object]:
        """What the pause record names: the check, its tests and its first error line."""
        return {"check": self.check, "tests": list(self.tests), "error": self.error}


def checks_failure_of(result: object) -> ChecksFailure | None:
    """The failed local check a delivery's summary names, or None when its checks passed.

    A delivery whose local checks failed still opens a draft and returns its
    summary; ``failed_check``, ``failing_tests`` and ``first_error`` say what
    failed there.
    Like :func:`failure_failed_test`, the loop reads it off what the delivery
    hands back, never from the delivery itself (ADR-DEV-012).
    """
    if not isinstance(result, dict):
        return None
    check, tests = result.get("failed_check"), result.get("failing_tests")
    if not isinstance(check, str) or not check:
        return None
    named = tuple(sorted(str(test) for test in tests)) if isinstance(tests, list) else ()
    error = result.get("first_error")
    return ChecksFailure(check, named, error.strip() if isinstance(error, str) else "")
