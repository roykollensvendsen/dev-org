"""The rig lifecycle: stop, upgrade, start, restart (t-GH-531).

Restarting dev-org (to pick up a changed ``opencode.jsonc`` or a new OpenCode
version) must be safe for every session dev-org itself runs: an ``opencode
acp`` engine session mid-delivery dies on a hard stop and leaves the
aborted-worktree mess. The three-phase form separates the steps so each phase
is inspectable, testable and independently safe, and ``dev-org restart`` is
only a convenience alias.

This module is the lifecycle *policy*; it knows only contracts and hooks, like
the rest of the core (ADR-DEV-011, ADR-DEV-012). It never names a concrete
adapter or engine and it never constructs a kill/``pkill`` command line: the
drain asks every running loop to stop at its own next boundary through the
shared interrupt marker, so an in-flight delivery finishes and nothing is cut
mid-run (issue #225, the rule behind #529 and #524).

A lifecycle is constructed with the real sources at the boundary (the command
modules compose them): a function that lists the engine processes dev-org
started (the owner-marked ``opencode acp``/``serve`` processes), a function
that names a delivery still in flight, a function that writes the drain
request, a journal, and the service launcher and version probe for the
``update`` and ``start`` phases.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: The default time ``stop`` waits for a safe moment before giving up. The
#: bounded default (2 h) means a stop never waits forever; a run that waited
#: the whole budget exits non-zero and touches nothing (the acceptance
#: criteria's timeout rule).
DEFAULT_WAIT = timedelta(hours=2)

#: How often ``stop`` re-probes for a safe moment.
_POLL_S = 5

#: Minutes per hour, as a named constant (ruff's magic-value rule).
_MINUTES_PER_HOUR = 60


@dataclass(frozen=True)
class LiveDelivery:
    """One delivery still in flight that stands between a stop and a safe moment."""

    name: str
    attempt: str
    age: str
    title: str = ""


@dataclass(frozen=True)
class RigState:
    """Everything the lifecycle can see right now: none of it is guessed.

    ``engine_sessions`` are the ``opencode acp``/``serve`` processes dev-org
    started (owner-marked). ``delivery`` is the flow of a ``t-GH-*`` delivery
    still in flight, or None. A stale tmux view of a finished delivery is not
    a live delivery (``delivery`` stays None even when such a view remains).
    """

    engine_sessions: tuple[str, ...] = ()
    delivery: LiveDelivery | None = None

    @property
    def live(self) -> bool:
        """Whether anything stands in the way of a safe stop right now."""
        return bool(self.engine_sessions) or self.delivery is not None

    @property
    def reason(self) -> str | None:
        """A concrete line naming what keeps the rig busy, or None when safe.

        The acceptance criteria's ``stop`` wait message: when a delivery is
        live it reads ``not yet — <delivery> is running (attempt <id>, <age>)``;
        when only engine sessions remain it names them. None when the rig is
        already safe, so the caller knows a drain can proceed.
        """
        if self.delivery is not None:
            return (
                f"not yet — {self.delivery.name} is running "
                f"(attempt {self.delivery.attempt}, {self.delivery.age})"
            )
        if self.engine_sessions:
            return "not yet — engine session(s) still live: " + ", ".join(
                f"{name}" for name in self.engine_sessions
            )
        return None


@dataclass
class RigLifecycle:
    """The three-phase rig lifecycle, with the real sources injected at the edge.

    Every outside effect travels through a hook so a test can stand in for the
    process table, the deliveries, the drain request, the journal, the service
    launcher and the version probe. The default hooks are the ones a command
    module composes from :mod:`dev_org.service` and :mod:`dev_org.agents`.
    """

    state: Callable[[], RigState]
    drain: Callable[[], None]
    journal: Callable[[str, dict[str, object]], None]
    launcher: Callable[[], str | None] | None = None
    probe_version: Callable[[], str | None] | None = None
    upgrade: Callable[[str], tuple[bool, str]] | None = None
    wait_total: timedelta = DEFAULT_WAIT
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    _poll_s: float = _POLL_S

    # -- stop ------------------------------------------------------------

    def safe_state(self) -> str | None:
        """Why the rig is not yet safe, or None when a drain may proceed (t-GH-531).

        A command prints this line and, when the rig is busy, either waits or
        refuses. It is the single transparent statement every phase's guard
        shares, so ``stop`` and ``update`` never disagree about what is live.
        """
        return self.state().reason

    def wait_for_safe(
        self,
        *,
        on_attempt: Callable[[str | None], None] | None = None,
    ) -> tuple[bool, str | None]:
        """Wait (bounded by ``wait_total``) for a safe moment to drain.

        Returns ``(True, None)`` when the rig becomes safe inside the budget,
        else ``(False, reason)``. A run that waited the whole timeout reports
        it and returns ``False`` without touching anything — the acceptance
        criteria's timeout exits non-zero. ``on_attempt`` (when given) is
        called before each re-probe with the current reason, so the caller can
        print the wait line once and keep it honest.
        """
        deadline = time.monotonic() + self.wait_total.total_seconds()
        while True:
            reason = self.safe_state()
            if reason is None:
                return True, None
            if time.monotonic() >= deadline:
                return False, reason
            if on_attempt is not None:
                on_attempt(reason)
            time.sleep(self._poll_s)

    def drain_engine_sessions(self) -> None:
        """Ask every loop to stop at its next boundary; nothing is ever killed.

        The drain writes the shared interrupt request the loops poll at their
        next cycle boundary (issue #225): an in-flight delivery is allowed to
        finish before the loop exits, so a delivery is never cut mid-run. This
        is the same graceful request ``dev-org interrupt`` writes, reached here
        through the injected ``drain`` hook; no ``kill``/``pkill`` command line
        is ever constructed. The request is written whether or not an engine
        session is currently visible, so a loop dev-org started is always asked
        to stop.
        """
        self.drain()
        self._journal("rig.stop.drained", {"reason": "loops asked to stop at their boundary"})

    # -- update ----------------------------------------------------------

    def refuse_if_live(self) -> str | None:
        """The refusal line when an update cannot run now, or None when stopped.

        The acceptance criteria's ``update`` guard: ``stop first: N sessions
        running``. A name and a count are concrete; the refusal names what is
        live so the operator knows exactly what to stop first.
        """
        state = self.state()
        if not state.live:
            return None
        parts = []
        if state.delivery is not None:
            parts.append(f"{state.delivery.name} running (attempt {state.delivery.attempt})")
        if state.engine_sessions:
            parts.append(f"{len(state.engine_sessions)} engine session(s) running")
        return "stop first: " + "; ".join(parts)

    def upgrade_opencode(self, target: str) -> tuple[bool, str]:
        """Upgrade OpenCode to ``target`` and verify the running version.

        Only called while the rig is stopped (the command refuses first). Runs
        the injected ``upgrade`` hook (``opencode upgrade <target>``), then
        verifies with the injected version probe (``opencode --version``).
        A failed upgrade or a failed verification is ``(False, detail)`` and
        changes nothing else; the previous version remains.
        """
        if self.upgrade is None or self.probe_version is None:
            return False, "upgrade is not configured on this host"
        ok, detail = self.upgrade(target)
        if not ok:
            self._journal("rig.update.failed", {"target": target, "detail": detail})
            return False, detail
        verified = self.probe_version()
        if not verified:
            message = f"opencode upgrade {target} finished but the new version could not be confirmed"
            self._journal("rig.update.failed", {"target": target, "detail": message})
            return False, message
        self._journal(
            "rig.update.verified",
            {"target": target, "running": verified},
            detail=verified,
        )
        return True, verified

    # -- start -----------------------------------------------------------

    def start_service(self) -> tuple[bool, str]:
        """Start dev-org's OpenCode service (idempotent; never double-starts).

        Returns ``(True, name)`` when the service is running, whether it was
        just started or was already up (a start guard, like the watch's
        single-instance guard). ``(False, message)`` when it could not be
        started. The operator's own interactive session is never touched.
        """
        if self.launcher is None:
            return False, "no service launcher is configured on this host"
        name = self.launcher()
        if name is None:
            return False, "the OpenCode service could not be started"
        self._journal("rig.start.started", {"service": name}, detail=name)
        return True, name

    # -- journal ---------------------------------------------------------

    def _journal(self, event_type: str, payload: Mapping[str, object], *, detail: str = "") -> None:
        """Append one lifecycle step to the journal, carrying the step's detail."""
        record: dict[str, object] = {
            "event_type": event_type,
            "occurred_at": self.now().isoformat(),
            "payload": dict(payload),
        }
        if detail:
            record["detail"] = detail
        self.journal(event_type, record)


def alive_age(
    started_at: datetime,
    *,
    now: datetime | None = None,
) -> str:
    """A delivery's age as a short, human-readable line ("14 min" / "2 h 3 min").

    ``started_at`` may be an iso string or a datetime; an unparseable start
    reads as "age unknown", never a guessed number (the acceptance criteria
    name the age so the wait message is honest).
    """
    moment = now if now is not None else datetime.now(UTC)
    if isinstance(started_at, str):
        try:
            started_at = datetime.fromisoformat(started_at)
        except ValueError:
            return "age unknown"
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=UTC)
    seconds = max(0, int((moment - started_at).total_seconds()))
    minutes = seconds // 60
    if minutes < 1:
        return "now"
    if minutes < _MINUTES_PER_HOUR:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, _MINUTES_PER_HOUR)
    if minutes == 0:
        return f"{hours} h"
    return f"{hours} h {minutes} min"
