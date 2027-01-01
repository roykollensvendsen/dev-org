"""Reads the moment a provider's usage limit resets from the provider's own words (DEL-R20).

An engine that hits a usage limit says when the limit ends in one of a few
ways: a written moment (``2026-12-28T15:00:00Z``), seconds since 1970 after a
bar (``usage limit reached|1798473600``), a wait (``try again in 2 hours 5
minutes``), or a time of day (``resets 3pm (Europe/Oslo)``). The board loop
pauses until that moment and then resumes by itself (issue #5932). This
module only reads text, so it knows no engine.
"""

from __future__ import annotations

import re
from contextlib import suppress
from datetime import UTC, datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

#: A moment written out, such as ``2026-12-28T15:00:00Z``, read as UTC when it names no zone.
_MOMENT = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?")
#: Seconds since 1970 after a bar, as Claude Code writes ``usage limit reached|1798473600``.
_EPOCH = re.compile(r"\|\s*(\d{10})(?!\d)")
#: One amount of time, such as ``20 minutes`` or ``3h``.
_AMOUNT = r"\d+\s*(?:hours?|h|minutes?|min|m|seconds?|sec|s)\b"
#: A wait from now, such as ``try again in 20 minutes``, ``resets in 3h`` or ``in 2 hours 5 minutes``.
_WAIT = re.compile(
    rf"(?:again|retry|resets?|after)\s+(?:(?:in|after)\s*)?((?:{_AMOUNT}(?:\s*,?\s*(?:and\s+)?)?)+)"
)
#: One amount inside a wait, its number and the first letter of its unit.
_ONE_AMOUNT = re.compile(r"(\d+)\s*([hms])")
#: A time of day, such as ``resets 3pm (Europe/Oslo)`` or ``try again at 3:05 PM``.
_CLOCK = re.compile(
    r"(?:resets?|again|until)\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)?(?:\s*\(([\w/+-]+)\))?",
    re.IGNORECASE,
)
_SECONDS = {"h": 3600, "m": 60, "s": 1}
_HOURS_A_DAY, _HALF_DAY, _LAST_MINUTE = 24, 12, 59


def written_moment(text: str, _now: datetime) -> datetime | None:
    """The moment the text writes out, read as UTC when it names no zone."""
    moment = _MOMENT.search(text.upper())
    if moment is None:
        return None
    with suppress(ValueError):
        found = datetime.fromisoformat(moment.group(0).replace(" ", "T"))
        return found if found.tzinfo is not None else found.replace(tzinfo=UTC)
    return None


def epoch_moment(text: str, _now: datetime) -> datetime | None:
    """The moment the seconds since 1970 after a bar name."""
    found = _EPOCH.search(text)
    return None if found is None else datetime.fromtimestamp(int(found.group(1)), UTC)


def wait_moment(text: str, now: datetime) -> datetime | None:
    """``now`` plus the wait the text names, every amount of it added up."""
    found = _WAIT.search(text.lower())
    if found is None:
        return None
    seconds = sum(int(number) * _SECONDS[unit] for number, unit in _ONE_AMOUNT.findall(found.group(1)))
    return now + timedelta(seconds=seconds)


def _zone(name: str | None) -> tzinfo | None:
    """The zone a name in brackets names, the machine's own zone without one, or None when unknown."""
    if name is None:
        return datetime.now().astimezone().tzinfo
    if name.upper() == "UTC":
        return UTC
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError, ValueError:
        return None


def _hour(hour: int, half: str | None) -> int | None:
    """The hour on a 24-hour clock, or None when it cannot be one."""
    if half is None:
        return hour if hour < _HOURS_A_DAY else None
    if not 1 <= hour <= _HALF_DAY:
        return None
    return hour % _HALF_DAY + (_HALF_DAY if half.lower().startswith("p") else 0)


def clock_moment(text: str, now: datetime) -> datetime | None:
    """The next moment after ``now`` at the time of day the text names.

    A bare number such as ``resets 3`` is no time of day: it needs minutes or
    ``am``/``pm``. Without a zone in brackets the machine's own zone is read,
    because the engine that wrote the words runs on the same machine.
    """
    found = _CLOCK.search(text)
    if found is None or (found.group(2) is None and found.group(3) is None):
        return None
    hour, zone = _hour(int(found.group(1)), found.group(3)), _zone(found.group(4))
    minute = int(found.group(2) or 0)
    if hour is None or zone is None or minute > _LAST_MINUTE:
        return None
    local = now.astimezone(zone)
    moment = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if moment <= local:
        moment += timedelta(days=1)
    return moment.astimezone(UTC)


#: The ways a reset is read, tried in this order; the first that names a moment wins.
_READERS = (written_moment, epoch_moment, wait_moment, clock_moment)


def reset_time(text: str, now: datetime) -> datetime | None:
    """The moment a refusal's limit resets, read against ``now``; None when the text names none."""
    for read in _READERS:
        found = read(text, now)
        if found is not None:
            return found
    return None


__all__ = ["clock_moment", "epoch_moment", "reset_time", "wait_moment", "written_moment"]
