"""The loop's limits, read as one ``[limits]`` table and parsed to concrete values.

Every limit the loop (the program that picks and delivers issues) respects is
a number the operator sets once, in the settings file (DEL-R11). This module
owns the *pure* part of that: it knows the keys and their DEL-R11
defaults, knows how to turn a duration text (``"5m"``, ``"30s"``, ``"2h"``)
into seconds and a count into an int, and turns a ``[limits]`` table into a
:class:`Limits` object with every default applied. An unknown key or a value
that does not parse is refused with a :class:`LimitsError` that names the
file, the line and the key, so the operator fixes exactly the offending line.

The module never touches the filesystem. Reading the settings file is the
caller's job (the composition root, ``service.py``), which passes the file's
text and path in — so the line numbers are computed here, in the core, from
data it has already been handed, rather than the core reaching for a path
itself (ADR-DEV-012: the core depends on contracts, never on concrete
adapters; a file on disk is a concrete thing).

A limit that is *used* today — the attempt time, the local-checks time, the
look interval, the number of deliveries at once — is wired from the parsed
:class:`Limits` into the delivery and the loop. The remaining lines
(``attempts_per_issue``, ``quiet_after``, ``checks_time``) are read and
defaulted here so the settings table is complete, and belong to the later
deliveries that decide what the loop does when a limit is reached (out of the
scope of t-GH-696).
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: The keys of the ``[limits]`` table, in the order the delivery page
#: lists them. The value each parses to is a duration (seconds) or a count.
#: ``Defaults`` carries the DEL-R11 value for an absent line; the key names
#: are the ``Line in [limits]`` column of the limits table.
_LIMIT_KEYS: tuple[str, ...] = (
    "look_every",
    "attempt_time",
    "attempts_per_issue",
    "running_at_once",
    "quiet_after",
    "local_checks_time",
    "checks_time",
    "memory_per_delivery",
    "disk_per_delivery",
    "temp_per_delivery",
    "cores_per_delivery",
)

#: Which keys are durations (a whole number above zero plus ``s``/``m``/``h``)
#: and which are plain whole-number counts.
DURATION_KEYS: frozenset[str] = frozenset(
    {"look_every", "attempt_time", "quiet_after", "local_checks_time", "checks_time"}
)
_COUNT_KEYS: frozenset[str] = frozenset({"attempts_per_issue", "running_at_once", "cores_per_delivery"})
#: Sizes: the room one delivery needs, a whole number above zero plus ``M`` or ``G`` (issue #1102).
SIZE_KEYS: frozenset[str] = frozenset({"memory_per_delivery", "disk_per_delivery", "temp_per_delivery"})

#: The DEL-R11 default for each absent line, in the settings' own words. A
#: duration's default parses to the seconds the running code already uses.
DEFAULT_LITERALS: dict[str, str] = {
    "look_every": "60s",
    "attempt_time": "30m",
    "attempts_per_issue": "3",
    "running_at_once": "2",
    "quiet_after": "10m",
    "local_checks_time": "30m",
    "checks_time": "60m",
    # Measured room per delivery with margin (issue #1102): a working copy is
    # about 12 MiB, and one full test run leaves well under 1 GiB in the
    # temporary folder. Memory keeps the figure of issue #352.
    "memory_per_delivery": "4G",
    "disk_per_delivery": "1G",
    "temp_per_delivery": "2G",
    # A delivery spends most of its time waiting on its engine, not running
    # tests, so 4 cores each left 12-core machines with idle lanes (issue #1479),
    # and 2 each still held a small machine below running_at_once (issue #1563).
    "cores_per_delivery": "1",
}

#: Seconds in one minute and one hour, for ``parse_duration``.
_MINUTES = 60
_HOURS = 60 * 60

#: A duration's shape: a whole number above zero, then one of ``s``, ``m``, ``h``.
_DURATION_RE = re.compile(r"^([1-9][0-9]*)\s*(s|m|h)$")
#: A size's shape: a whole number above zero, then ``M`` (MiB) or ``G`` (GiB).
_SIZE_RE = re.compile(r"^([1-9][0-9]*)\s*(M|G)$")
_SIZE_UNITS = {"M": 1024**2, "G": 1024**3}


class LimitsError(ValueError):
    """One line of the ``[limits]`` table refused a parse, naming where.

    The message names the file, the line and the key so the operator can fix
    exactly the offending line: the short reason, ``in <file>`` when the file
    is known, ``line <n>`` when the offending value could be located, and the
    key. Carried fields let the caller print the refusal without re-formatting
    it (DEL-R11: an unreadable file, an unknown key or an unparseable value
    starts nothing and exits 1).
    """

    def __init__(
        self,
        key: str,
        reason: str,
        *,
        file: str | None = None,
        line: int | None = None,
        value: str | None = None,
    ) -> None:
        """Bind the key, the reason and the location of the offending value."""
        self.key = key
        self.reason = reason
        self.file = file
        self.line = line
        self.value = value
        where = ""
        if file:
            where += f" in {file}"
        if line is not None:
            where += f", line {line}"
        super().__init__(f"{key}{where}: {reason}")

    @property
    def is_unknown_key(self) -> bool:
        """Whether this is a key that is not one of the limits."""
        return self.key not in _LIMIT_KEYS


@final
@dataclass(frozen=True)
class Limits:
    """The loop's limits, every one with a concrete value.

    All values are the durations in seconds or the whole-number counts the
    running code consumes: ``look_every``, ``attempt_time`` etc. are seconds,
    ``attempts_per_issue`` and ``running_at_once`` are counts. An absent line
    holds the DEL-R11 default (DEL-R11's second sentence).
    """

    look_every_s: int
    attempt_time_s: int
    attempts_per_issue: int
    running_at_once: int
    quiet_after_s: int
    local_checks_time_s: int
    checks_time_s: int
    memory_per_delivery: int = 4 * 1024**3
    disk_per_delivery: int = 1024**3
    temp_per_delivery: int = 2 * 1024**3
    cores_per_delivery: int = 1


def parse_duration(text: str, *, key: str, file: str | None = None, line: int | None = None) -> int:
    """One duration text as whole seconds, or a parse error.

    A duration is a whole number above zero followed by ``s``, ``m`` or ``h``
    (DEL-R11). ``text`` is the value's own words; a value that does not parse
    raises :class:`LimitsError` naming the file, line and key. The caller that
    already located the value supplies the line; parse duration errors from a
    line found elsewhere re-use the key.
    """
    match = _DURATION_RE.match(text.strip())
    if match is None:
        raise LimitsError(
            key,
            f"{text!r} is not a duration; a duration is a whole number above zero followed by s, m or h",
            file=file,
            line=line,
            value=text,
        )
    number = int(match.group(1))
    unit = match.group(2)
    multiplier = {"s": 1, "m": _MINUTES, "h": _HOURS}[unit]
    return number * multiplier


def _count(text: str, *, key: str, file: str | None, line: int | None) -> int:
    """One whole-number count value, or a parse error."""
    stripped = text.strip()
    if not stripped.isdigit() or int(stripped) <= 0:
        raise LimitsError(
            key,
            f"{text!r} is not a positive whole number",
            file=file,
            line=line,
            value=text,
        )
    return int(stripped)


def _size(text: str, *, key: str, file: str | None, line: int | None) -> int:
    """One size value (``"512M"``, ``"2G"``) as bytes, or a parse error."""
    match = _SIZE_RE.match(text.strip())
    if match is None:
        reason = f"{text!r} is not a size; a size is a whole number above zero followed by M or G"
        raise LimitsError(key, reason, file=file, line=line, value=text)
    return int(match.group(1)) * _SIZE_UNITS[match.group(2)]


def _value_line(text: str, *, key: str, table_header_line: int) -> int | None:
    """The 1-based line of ``key =`` inside the ``[limits]`` table, or None.

    TOML parsing (``tomllib``) gives no line numbers, and the ``<<<Default``
    value of an absent line has none, so a key's own line is found by scanning
    the raw text between the ``[limits]`` header and the next table header.
    Returns None when the line cannot be located (a key read for its default,
    or a file too malformed to scan); the caller then names the file but no
    line rather than inventing one.
    """
    lines = text.splitlines()
    if not 1 <= table_header_line <= len(lines):
        return None
    # Walk from just after the ``[limits]`` header to the next table header
    # (or EOF), and take the first ``key =`` assignment line in that span.
    for index in range(table_header_line, len(lines)):
        stripped = lines[index].strip()
        if stripped.startswith("[") and stripped.endswith("]") and not stripped.startswith("[["):
            break  # a later table starts; the limits table has ended
        if re.match(rf"{re.escape(key)}\s*=", stripped):
            return index + 1
    return None


def _limits_section(markup: dict[str, object]) -> dict[str, object] | None:
    """The parsed ``[limits]`` table, or None when there is none."""
    table = markup.get("limits")
    if isinstance(table, dict):
        return table
    return None


def parse_limits(text: str, *, file: str | None = None) -> Limits:
    """Parse a settings file's text into concrete :class:`Limits`.

    ``text`` is the whole settings file (the caller has already read it);
    ``file`` is its path, used to name the file in an error and in no other
    way. The ``[limits]`` table is read and every known key resolved: a key
    that is present parses to its value, a key that is absent keeps the
    DEL-R11 default, and an unknown key or a value that does not parse raises
    :class:`LimitsError` naming the file, the line and the key. A file whose
    own TOML does not parse is a :class:`LimitsError` too, naming the file and
    the TOML parse message.

    This is the one place the keys and their defaults live; the caller
    never reaches into the table itself, so the settings and the running code
    cannot disagree about a default.
    """
    header_line: int | None = None
    try:
        markup = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        key = "the settings file"
        reason = f"the settings file does not parse as TOML: {error}"
        raise LimitsError(key, reason, file=file) from error
    # Locate the ``[limits]`` header line for the per-key line numbers.
    for index, line_text in enumerate(text.splitlines(), start=1):
        if line_text.strip() == "[limits]":
            header_line = index
            break
    table = _limits_section(markup)
    _reject_unknown_keys(table, text=text, file=file, header_line=header_line)
    # A file with no ``[limits]`` table at all means every default (DEL-R11);
    # a present table keeps the values it names and the DEL-R11 default for
    # every line it leaves out.
    values: dict[str, str] = dict(DEFAULT_LITERALS)
    if table is not None:
        for key in _LIMIT_KEYS:
            raw = table.get(key)
            if raw is not None:
                values[key] = str(raw)

    def resolve(key: str, raw: str) -> int:
        line = _value_line(text, key=key, table_header_line=header_line) if header_line else None
        if key in DURATION_KEYS:
            return parse_duration(raw, key=key, file=file, line=line)
        if key in SIZE_KEYS:
            return _size(raw, key=key, file=file, line=line)
        return _count(raw, key=key, file=file, line=line)

    return Limits(
        look_every_s=resolve("look_every", values["look_every"]),
        attempt_time_s=resolve("attempt_time", values["attempt_time"]),
        attempts_per_issue=resolve("attempts_per_issue", values["attempts_per_issue"]),
        running_at_once=resolve("running_at_once", values["running_at_once"]),
        quiet_after_s=resolve("quiet_after", values["quiet_after"]),
        local_checks_time_s=resolve("local_checks_time", values["local_checks_time"]),
        checks_time_s=resolve("checks_time", values["checks_time"]),
        memory_per_delivery=resolve("memory_per_delivery", values["memory_per_delivery"]),
        disk_per_delivery=resolve("disk_per_delivery", values["disk_per_delivery"]),
        temp_per_delivery=resolve("temp_per_delivery", values["temp_per_delivery"]),
        cores_per_delivery=resolve("cores_per_delivery", values["cores_per_delivery"]),
    )


def _reject_unknown_keys(
    table: dict[str, object] | None, *, text: str, file: str | None, header_line: int | None
) -> None:
    """Refuse any key in the ``[limits]`` table that is not one of the limits.

    An unknown key is a settings mistake the operator should see (DEL-R11: an
    unknown key starts nothing and names the file, line and key), not a value
    silently ignored — a typo like ``attempt_timee`` would otherwise change
    nothing and the operator would never know it was ignored.
    """
    if table is None:
        return
    for key in table:
        if key in _LIMIT_KEYS:
            continue
        key_name = str(key)
        line = _value_line(text, key=key_name, table_header_line=header_line) if header_line else None
        raise LimitsError(
            key_name,
            "not one of the limits; expected one of " + ", ".join(_LIMIT_KEYS),
            file=file,
            line=line,
            value=str(table[key]),
        )


__all__ = [
    "DEFAULT_LITERALS",
    "DURATION_KEYS",
    "SIZE_KEYS",
    "Limits",
    "LimitsError",
    "parse_duration",
    "parse_limits",
]


@final
@dataclass(frozen=True)
class Places:
    """How many deliveries the machine holds, as counted outside the core (issue #352).

    ``count`` is the smallest of the per-resource counts; ``short`` names the
    resource that set it and ``free`` says how much of that resource is free.
    The core receives only these counts, never how they were measured.
    """

    count: int
    short: str
    free: str


def lanes_for(places: Places | None, running_at_once: int) -> int:
    """The lanes to run: the smaller of the places and ``running_at_once``, never below one."""
    if places is None:
        return max(1, running_at_once)
    return max(1, min(places.count, running_at_once))


def lane_refusal(
    places: Places | None, named: Mapping[str, object], *, running: int, running_at_once: int
) -> tuple[str, dict[str, object]] | None:
    """The event a pick writes when no lane is free, or None when one is.

    ``loop.no_place`` when the machine, not the limit, is what is full: it
    names the short resource and how much of it is free. ``loop.skipped``
    when the configured ``running_at_once`` is reached.
    """
    if running >= running_at_once:
        reason = f"the loop already runs {running} deliveries at once (max {running_at_once})"
        return "loop.skipped", {**named, "reason": reason}
    if places is not None and running >= lanes_for(places, running_at_once):
        found = {"resource": places.short, "free": places.free, "places": places.count, "running": running}
        return "loop.no_place", {**named, **found}
    return None


#: An attempt that used at least this share of its time ran to its time (issue #1478).
RAN_TO_TIME_SHARE = 0.9
#: How many attempts in a row must run to their time before the loop acts.
RAN_TO_TIME_TIMES = 2
#: How much more time the next attempt gets once the pattern is seen.
MORE_TIME_FACTOR = 2


def keeps_running_to_time(
    durations_s: Sequence[int], budget_s: int, *, times: int = RAN_TO_TIME_TIMES
) -> bool:
    """Whether the last ``times`` attempts of one issue each ran to their time.

    ``durations_s`` are the issue's attempt durations, oldest first. One late
    attempt is chance; ``times`` in a row says the issue needs more time or a split.
    An attempt that ran past its whole time was stopped by the engine, so the
    last one doing so is enough on its own (issue #1570: issue #1542, 1475 s of 1320 s).
    """
    if budget_s <= 0 or times <= 0 or not durations_s:
        return False
    if durations_s[-1] >= budget_s:
        return True
    if len(durations_s) < times:
        return False
    return all(d >= budget_s * RAN_TO_TIME_SHARE for d in durations_s[-times:])


def attempt_time_for(limits: Limits, durations_s: Sequence[int], *, judged_s: int = 0) -> int:
    """The time the issue's next attempt gets: more once it keeps running to its time.

    ``judged_s`` is the time the flow diagnosis judges an attempt against. When it
    is shorter than the set time, lateness is judged against it, so an attempt the
    diagnosis calls late is one the loop notices too (issue #1583: issue #1512 ran
    1589 s and 1420 s, late by the diagnosis's 1320 s, unseen against a 30-minute time).
    """
    base = limits.attempt_time_s
    mark = min(base, judged_s) if judged_s > 0 else base
    if keeps_running_to_time(durations_s, mark):
        return base * MORE_TIME_FACTOR
    return base


def needs_split(durations_s: Sequence[int], budget_s: int) -> bool:
    """Whether more time already failed, so the issue should be split instead.

    The pattern was seen before the last attempt, so that attempt had more
    time, and it ran to its time again (issue #1723: issue #1668 ran 1359 s,
    then 1337 s and 2216 s against 1320 s with twice the time).
    """
    return keeps_running_to_time(durations_s[:-1], budget_s) and keeps_running_to_time(durations_s, budget_s)


def time_verdict(limits: Limits, durations_s: Sequence[int], *, judged_s: int = 0) -> str:
    """What the loop does about an issue's time: ``"set"``, ``"more"`` or ``"split"``.

    One answer for both remedies of issue #1769: an issue that keeps running to
    its time gets more, and one that ran out again with more is split instead.
    """
    mark = min(limits.attempt_time_s, judged_s) if judged_s > 0 else limits.attempt_time_s
    if needs_split(durations_s, mark):
        return "split"
    if attempt_time_for(limits, durations_s, judged_s=judged_s) > limits.attempt_time_s:
        return "more"
    return "set"


def split_for_time(
    limits: Limits, durations_by_issue: Mapping[str, Sequence[int]], *, judged_s: int = 0
) -> tuple[str, ...]:
    """The issues the loop asks to split because more time did not help them.

    ``durations_by_issue`` maps each open issue to its attempt durations, oldest
    first. Issue #1781 found five attempts that ran to their time; one of them
    (issue #1668) ran out again with twice the time, so its verdict is a split.
    """
    return tuple(
        issue
        for issue, durations in durations_by_issue.items()
        if time_verdict(limits, durations, judged_s=judged_s) == "split"
    )


def lanes_line(places: Places | None, running_at_once: int) -> str:
    """Name the lane count and what set it, for the loop's start line and ``dev-org flow``."""
    lanes = lanes_for(places, running_at_once)
    if places is None or places.count >= running_at_once:
        return f"{lanes} lane(s), set by running_at_once"
    return f"{lanes} lane(s), set by {places.short} ({places.free} free)"
