"""Pauses the loop while the hub lacks something every delivery needs (DEL-R49, DEL-R50).

The caller hands in the question; this file decides when the answer opens a
pause and when it ends one, so a missing key file never refuses one issue
after another.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from dev_org.core.board_loop.policy import failure_hub_check
from dev_org.core.delivery_error import DeliveryRefusedError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping


class MissingCheck(Protocol):
    """What the pause reads of one missing hub check; the caller's hub checks decide it."""

    @property
    def name(self) -> str:
        """The check's name, such as ``git`` or ``model``."""

    @property
    def found(self) -> str:
        """What the check found missing."""

    @property
    def fix(self) -> str | None:
        """The way to fix it, if one is known."""

    @property
    def command(self) -> str | None:
        """The command that fixes it, if one is known."""


@dataclass(frozen=True)
class RefusedCheck:
    """The hub check an attempt was refused on, as the refusal names it (issue #5847)."""

    name: str
    found: str
    fix: str | None = None
    command: str | None = None


class HubPause:
    """Asks the hub check at every look, and writes each pause and resume once."""

    def __init__(
        self,
        first_missing: Callable[[], MissingCheck | None],
        clock: Callable[[], float] = time.monotonic,
        recheck: Callable[[str], MissingCheck | None] | None = None,
    ) -> None:
        """Keep the questions to ask; the loop starts out not paused.

        ``recheck`` asks one named check again: the one an attempt was
        refused on, which the look's own question may not ask (issue #5847).
        """
        self._first_missing = first_missing
        self._clock = clock
        self._recheck = recheck
        self._missing_name: str | None = None
        self._refused_on: str | None = None
        self._paused_at = 0.0
        self._lock = threading.Lock()

    def holds(self, emit: Callable[[str, dict[str, object]], None]) -> bool:
        """Whether the hub lacks something now, so this look must pick nothing."""
        missing = self._first_missing() or self._still_refused()
        if missing is None:
            self._resume(emit)
            return False
        if missing.name != self._missing_name:
            self._pause(missing, emit)
        return True

    @property
    def is_open(self) -> bool:
        """Whether a pause is open now, so no further lane fills in this look."""
        return self._missing_name is not None

    def refused(self, missing: MissingCheck, emit: Callable[[str, dict[str, object]], None]) -> None:
        """Open the pause on the check an attempt was refused on, asked again at each look.

        Lanes run side by side, so two attempts started in the same look can
        both be refused at once; the lock lets only the first write the pause.
        """
        with self._lock:
            self._refused_on = missing.name
            if missing.name != self._missing_name:
                self._pause(missing, emit)

    def _still_refused(self) -> MissingCheck | None:
        """The check an attempt was refused on while it is still missing; forgotten once it holds."""
        if self._refused_on is None or self._recheck is None:
            self._refused_on = None
            return None
        missing = self._recheck(self._refused_on)
        if missing is None:
            self._refused_on = None
        return missing

    def _pause(self, missing: MissingCheck, emit: Callable[[str, dict[str, object]], None]) -> None:
        """Write the pause; another check going missing names itself in the same pause."""
        if self._missing_name is None:
            self._paused_at = self._clock()
        self._missing_name = missing.name
        fix = " ".join(part for part in (missing.fix, missing.command) if part)
        emit(
            "loop.paused",
            {
                "reason": "not_set_up",
                "check": missing.name,
                "found": missing.found,
                "fix": fix or "run dev-org doctor",
                "resumes": None,
            },
        )

    def _resume(self, emit: Callable[[str, dict[str, object]], None]) -> None:
        """Write the end of an open pause; nothing when none is open."""
        if self._missing_name is None:
            return
        check, self._missing_name = self._missing_name, None
        paused_s = int(self._clock() - self._paused_at)
        emit("loop.resumed", {"paused_s": paused_s, "by": "hub_check", "check": check})


def refused_hub_check(error: Exception) -> MissingCheck | None:
    """The hub check a refused attempt failed, with what was found and the fix, or ``None``."""
    name = failure_hub_check(error)
    if name is None:
        return None
    if isinstance(error, DeliveryRefusedError):
        return RefusedCheck(name, error.refusal.why, fix=error.refusal.next)
    return RefusedCheck(name, str(error))


class DiskPause:
    """Hears whether a watched disk is under its floor, and writes each pause and resume once (DEL-R50)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        """The loop starts out not paused."""
        self._clock = clock
        self._folder: str | None = None
        self._paused_at = 0.0

    def holds(self, low: Mapping[str, object] | None, emit: Callable[[str, dict[str, object]], None]) -> bool:
        """Whether the shortage the disk guard reports now, if any, keeps this look from picking."""
        if low is None:
            self._resume(emit)
            return False
        folder = str(low.get("folder", ""))
        if folder != self._folder:
            self._pause(folder, low, emit)
        return True

    def _pause(
        self, folder: str, low: Mapping[str, object], emit: Callable[[str, dict[str, object]], None]
    ) -> None:
        """Write the shortage and the pause; another short folder names itself in the same pause."""
        if self._folder is None:
            self._paused_at = self._clock()
        self._folder = folder
        emit("disk.low", dict(low))
        free, floor = low.get("free_bytes"), low.get("minimum_bytes")
        short = floor - free if isinstance(free, int) and isinstance(floor, int) else None
        emit(
            "loop.paused",
            {
                "reason": "hub_short",
                "folder": folder,
                "free_bytes": free,
                "floor_bytes": floor,
                "short_bytes": short,
                "resumes": None,
            },
        )

    def _resume(self, emit: Callable[[str, dict[str, object]], None]) -> None:
        """Write the end of an open pause; nothing when none is open."""
        if self._folder is None:
            return
        folder, self._folder = self._folder, None
        paused_s = int(self._clock() - self._paused_at)
        emit("loop.resumed", {"paused_s": paused_s, "by": "room_back", "folder": folder})


__all__ = ["DiskPause", "HubPause", "MissingCheck", "RefusedCheck", "refused_hub_check"]
