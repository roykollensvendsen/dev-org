"""Pauses the loop while the hub lacks something every delivery needs (DEL-R49).

The caller hands in the question; this file decides when the answer opens a
pause and when it ends one, so a missing key file never refuses one issue
after another.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.hub_checks import Check


class HubPause:
    """Asks the hub check at every look, and writes each pause and resume once."""

    def __init__(
        self, first_missing: Callable[[], Check | None], clock: Callable[[], float] = time.monotonic
    ) -> None:
        """Keep the question to ask; the loop starts out not paused."""
        self._first_missing = first_missing
        self._clock = clock
        self._missing_name: str | None = None
        self._paused_at = 0.0

    def holds(self, emit: Callable[[str, dict[str, object]], None]) -> bool:
        """Whether the hub lacks something now, so this look must pick nothing."""
        missing = self._first_missing()
        if missing is None:
            self._resume(emit)
            return False
        if missing.name != self._missing_name:
            self._pause(missing, emit)
        return True

    def _pause(self, missing: Check, emit: Callable[[str, dict[str, object]], None]) -> None:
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


__all__ = ["HubPause"]
