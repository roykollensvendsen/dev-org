"""When a hub brings its own dev-org code up to date (issue #1432).

A hub runs dev-org from a checkout of dev-org's own repository. This module
is the policy only: when an upgrade may run (no delivery in flight, and the
period has passed), and when the running loop must stop at its next cycle
boundary because the code under it moved. How the checkout is moved (git, the
environment sync) is the caller's step, known here only as a callable.

One place decides when a loop restarts on new code (issue #1662). When the
loop runs under the night watch's rig, the watch owns restarts: it pulls new
commits and asks for a graceful restart at most once per its own minimum
period (``RESTART_MIN_PERIOD``, 30 minutes). The watch says so by starting the
loop with ``DEVORG_RESTART_OWNER=night-watch``, and then the loop's own code
watch and scheduled upgrade are not armed at all (:func:`loop_owns_restarts`).
Two restarters that did not know of each other restarted the loop three
times in 30 minutes on 18 Dec. A hub without the watch has no owner set, and
keeps its own code watch and ``--upgrade-every`` period unchanged.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: The trace event a finished upgrade writes, with both commits.
UPGRADED_EVENT = "hub.upgraded"
#: The trace event a failed scheduled upgrade writes; the loop runs on.
UPGRADE_FAILED_EVENT = "hub.upgrade_failed"

_UNITS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
_PERIOD = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([smhd]?)\s*$")


#: The environment variable that names who restarts the loop on new code.
RESTART_OWNER_ENV = "DEVORG_RESTART_OWNER"
#: The owner the night watch writes when it starts the loop.
NIGHT_WATCH_OWNER = "night-watch"


def loop_owns_restarts(owner: str | None) -> bool:
    """Whether the loop itself may stop and restart when its code moves.

    ``owner`` is the value of :data:`RESTART_OWNER_ENV`. Empty or unset means
    nobody else restarts the loop, so it watches its own code; any named owner
    (the night watch) means that owner alone restarts it.
    """
    return not (owner or "").strip()


class UpgradeError(Exception):
    """The checkout could not be moved or its environment synced."""


@dataclass(frozen=True)
class Upgraded:
    """The commit the hub ran before an upgrade, and the one it runs after."""

    old: str
    new: str

    @property
    def changed(self) -> bool:
        """Whether the upgrade moved the hub to another commit."""
        return self.old != self.new


def parse_period(text: str) -> float:
    """Seconds in a period such as ``1h``, ``30m``, ``90s`` or ``3600``."""
    match = _PERIOD.match(text)
    if match is None or float(match.group(1)) <= 0:
        msg = f"not a period: {text!r} (use a number with s, m, h or d, such as 1h)"
        raise ValueError(msg)
    return float(match.group(1)) * _UNITS[match.group(2)]


class CodeWatch:
    """Stop the loop at its next boundary once the code under it moved.

    ``head`` reads the commit the hub's checkout is on. The commit seen when
    the watch is made is the code this process runs; once ``head`` names
    another, the code on disk is newer than the code in memory, so the loop
    is asked to stop at its next cycle boundary (an in-flight delivery still
    finishes) and the caller starts it again on the new code.

    ``judge`` is the caller's restart decision (DEL-R58): given the commit
    the loop started on and the new one, it answers whether a restart is
    needed and why. A head that needs none leaves the loop running and hands
    ``on_kept`` one line naming the commits and why; each new head is judged
    once. Without a judge every move restarts.
    """

    def __init__(
        self,
        head: Callable[[], str | None],
        judge: Callable[[str, str], tuple[bool, str]] | None = None,
        on_kept: Callable[[str], None] | None = None,
    ) -> None:
        """Remember the commit this process runs, read through ``head``."""
        self._head = head
        self._judge = judge
        self._on_kept = on_kept
        self._judged: str | None = None
        self.started_on = head()
        self.moved_to: str | None = None

    def __call__(self) -> str | None:
        """The stop's author once the code moved, else None."""
        if self.moved_to is None and self.started_on is not None:
            now = self._head()
            if now is not None and now not in (self.started_on, self._judged):
                self._judged = now
                self.moved_to = now if self._needs_restart(self.started_on, now) else None
        if self.moved_to is None:
            return None
        return f"hub upgrade {self.started_on} -> {self.moved_to}"

    def _needs_restart(self, old: str, new: str) -> bool:
        if self._judge is None:
            return True
        restart, why = self._judge(old, new)
        if not restart and self._on_kept is not None:
            self._on_kept(f"code moved {old[:12]} -> {new[:12]}; the loop keeps running: {why}")
        return restart


class IdleUpgrade:
    """Run the hub's upgrade on its own, every period, while no delivery runs.

    Asked at each cycle boundary. It runs ``upgrade`` only when ``busy()``
    is zero and ``every_s`` has passed since the last try (the first try is
    one period after start, since the loop refuses to start on a stale
    checkout). A changed commit writes ``hub.upgraded`` with both commits; a
    failure writes ``hub.upgrade_failed`` and the loop runs on.
    """

    def __init__(
        self,
        upgrade: Callable[[], Upgraded],
        *,
        busy: Callable[[], int],
        every_s: float,
        on_event: Callable[[str, dict[str, object]], None],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Hold the step, the busy count, the period, the trace and the clock."""
        self._upgrade = upgrade
        self._busy = busy
        self._every_s = every_s
        self._on_event = on_event
        self._clock = clock
        self._due = clock() + every_s

    def __call__(self) -> None:
        """Run the upgrade when it is due and no delivery runs."""
        now = self._clock()
        if now < self._due or self._busy():
            return
        self._due = now + self._every_s
        try:
            result = self._upgrade()
        except UpgradeError as error:
            self._on_event(UPGRADE_FAILED_EVENT, {"why": str(error)})
            return
        if result.changed:
            self._on_event(UPGRADED_EVENT, {"old": result.old, "new": result.new})


def stop_for_upgrade(
    stop: Callable[[], str | None],
    watch: CodeWatch,
    scheduled: IdleUpgrade | None = None,
) -> Callable[[], str | None]:
    """The loop's stop question, widened to stop once the hub's code moved.

    Any other stop request wins. Otherwise the scheduled upgrade gets its
    chance, and the watch says whether the code on disk is now newer.
    """

    def ask() -> str | None:
        author = stop()
        if author is not None:
            return author
        if scheduled is not None:
            scheduled()
        return watch()

    return ask
