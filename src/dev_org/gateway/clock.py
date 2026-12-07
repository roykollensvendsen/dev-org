"""The clock seam (GEN-R44): the program's one time source.

The seam table on the generations page names the clock as a place a test
gives the program a stand-in for the outside world: ``DEVORG_CLOCK`` holds
an ISO 8601 time, the program reads this time and never the real one, and
the clock stands still until a test moves it by giving the next command a
later time. With no setting, the real clock is the default, as the real
board and the real engine remain the default.

The clock is a gateway adapter because it reads the environment, the way
every other seam reads its setting. The core never names it: the callers
that need a time (the scripted engine, the log writer) are given one by
the composition root (ADR-DEV-012).
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

#: The setting that names the clock's time (GEN-R44).
CLOCK_ENV = "DEVORG_CLOCK"


def parse_clock(value: str) -> datetime:
    """One ISO 8601 time as an aware datetime; a naive time is read as UTC.

    The story's times are CET and the engine script's are UTC (the script
    carries ``Z``); both parse here and compare as instants, so a look at
    09:00:05+01:00 and a step at 08:00:05Z are the same moment.
    """
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        msg = f"DEVORG_CLOCK is not an ISO 8601 time: {value!r}"
        raise ValueError(msg) from None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


class Clock:
    """The one time the program reads (GEN-R44).

    With ``DEVORG_CLOCK`` set, :meth:`now` returns that fixed time and the
    real clock is never consulted; a test moves the clock by setting a
    later time for the next command. With no setting, :meth:`now` returns
    the real time, so the default behaviour is unchanged.
    """

    def __init__(self, env: dict[str, str] | None = None) -> None:
        """Bind the clock to the environment's setting, if any."""
        env_map = os.environ if env is None else env
        value = env_map.get(CLOCK_ENV, "").strip()
        self._fixed = parse_clock(value) if value else None

    @property
    def fixed(self) -> bool:
        """Whether the clock stands at a set time rather than the real one."""
        return self._fixed is not None

    def now(self) -> datetime:
        """The program's one time: the set time, or the real time."""
        if self._fixed is not None:
            return self._fixed
        return datetime.now(UTC)


__all__ = ["CLOCK_ENV", "Clock", "parse_clock"]
