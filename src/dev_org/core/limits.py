"""The loop's limits, read as one ``[limits]`` table and parsed to concrete values.

Every limit the loop (the program that picks and delivers issues) respects is
a number the operator sets once, in the settings file (DEL-R11). This module
owns the *pure* part of that: it knows the seven keys and their DEL-R11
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
from typing import final

#: The seven keys of the ``[limits]`` table, in the order the delivery page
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
)

#: Which keys are durations (a whole number above zero plus ``s``/``m``/``h``)
#: and which are plain whole-number counts.
DURATION_KEYS: frozenset[str] = frozenset(
    {"look_every", "attempt_time", "quiet_after", "local_checks_time", "checks_time"}
)
_COUNT_KEYS: frozenset[str] = frozenset({"attempts_per_issue", "running_at_once"})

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
}

#: Seconds in one minute and one hour, for ``parse_duration``.
_MINUTES = 60
_HOURS = 60 * 60

#: A duration's shape: a whole number above zero, then one of ``s``, ``m``, ``h``.
_DURATION_RE = re.compile(r"^([1-9][0-9]*)\s*(s|m|h)$")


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
        """Whether this is a key that is not one of the seven limits."""
        return self.key not in _LIMIT_KEYS


@final
@dataclass(frozen=True)
class Limits:
    """The loop's seven limits, every one with a concrete value.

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

    This is the one place the seven keys and their defaults live; the caller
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
        return _count(raw, key=key, file=file, line=line)

    return Limits(
        look_every_s=resolve("look_every", values["look_every"]),
        attempt_time_s=resolve("attempt_time", values["attempt_time"]),
        attempts_per_issue=resolve("attempts_per_issue", values["attempts_per_issue"]),
        running_at_once=resolve("running_at_once", values["running_at_once"]),
        quiet_after_s=resolve("quiet_after", values["quiet_after"]),
        local_checks_time_s=resolve("local_checks_time", values["local_checks_time"]),
        checks_time_s=resolve("checks_time", values["checks_time"]),
    )


def _reject_unknown_keys(
    table: dict[str, object] | None, *, text: str, file: str | None, header_line: int | None
) -> None:
    """Refuse any key in the ``[limits]`` table that is not one of the seven.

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
            "not one of the seven limits; expected one of " + ", ".join(_LIMIT_KEYS),
            file=file,
            line=line,
            value=str(table[key]),
        )


@final
@dataclass(frozen=True)
class MachineResources:
    """What a machine can hold: cores and the free memory and disk on its folders.

    ``cores`` is the number of processors the loop can run test workers
    across. ``free_memory_bytes`` is the memory free for one working copy and
    its suite, and ``free_disk_bytes`` the free disk under the working-copy
    and temporary folders. These are the *counts* the core consumes (AC3 of
    t-GH-352): measuring them is the caller's job (``dev_org.runtime.capacity``
    measures the real machine), never the core's, so a test hands the core a
    stand-in machine of one core and little disk exactly as it pleases.
    """

    cores: int
    free_memory_bytes: int
    free_disk_bytes: int


@final
@dataclass(frozen=True)
class DeliveryRequirements:
    """The named minimum resources one delivery needs at once (t-GH-352).

    ``workers_per_delivery`` is how many test workers one delivery runs
    (its suite runs those in parallel), ``memory_bytes_per_delivery`` the
    memory one delivery's engine and suite need, and
    ``disk_bytes_per_delivery`` the disk one working copy and its scratch
    fill under the working-copy and temporary folders. Each is a floor: the
    machine's places are its whole resources divided by these.
    """

    workers_per_delivery: int
    memory_bytes_per_delivery: int
    disk_bytes_per_delivery: int

    @staticmethod
    def defaults() -> DeliveryRequirements:
        """The named minimums for a delivery on any machine (t-GH-352).

        The floor one delivery needs: 1 test worker, and half a gigabyte of
        memory and of disk. A delivery that needs more is a per-machine
        override the caller supplies; these are the values the loop holds
        when the operator names none.
        """
        return DeliveryRequirements(
            workers_per_delivery=1,
            memory_bytes_per_delivery=512 * 1024 * 1024,
            disk_bytes_per_delivery=512 * 1024 * 1024,
        )


@final
@dataclass(frozen=True)
class Placement:
    """How many deliveries fit at once and which resource set the count.

    ``places`` is the machine's capacity as whole deliveries: the smallest
    of its cores, memory and disk each divided by that resource's
    per-delivery minimum (t-GH-352). ``limiting`` names which resource set
    it — one of ``cores``, ``memory``, ``disk`` — so the loop can say on its
    start line and on ``loop.no_place`` what actually bounds the machine.
    """

    places: int
    limiting: str


def places(resources: MachineResources, requirements: DeliveryRequirements) -> Placement:
    """The deliveries that fit on a machine at once, and the tightest resource.

    Each resource gives how many deliveries it can hold — its total divided
    by that resource's per-delivery minimum, rounded down — and the machine
    holds the smallest of the three. ``limiting`` is the resource that set
    that smallest count (the first that ties), so a machine short on disk
    names ``disk``, not the cores it has in plenty. A negative or zero
    count is impossible (every input is a positive count), but the floors
    keep a divide-by-zero error away by construction.
    """
    core_places = resources.cores // requirements.workers_per_delivery
    memory_places = resources.free_memory_bytes // requirements.memory_bytes_per_delivery
    disk_places = resources.free_disk_bytes // requirements.disk_bytes_per_delivery
    count = min(core_places, memory_places, disk_places)
    if count == core_places:
        limiting = "cores"
    elif count == memory_places:
        limiting = "memory"
    else:
        limiting = "disk"
    return Placement(places=count, limiting=limiting)


def capacity_lanes(placement: Placement, running_at_once: int) -> int:
    """The lanes the loop runs: the machine's places, capped, never fewer than 1.

    The loop delivers at most ``running_at_once`` deliveries at once (DEL-R11,
    default two), but never more than the machine can hold at once
    (t-GH-352): on a machine that fits one delivery, two lanes would make
    both fail instead of one succeeding. The result is the smaller of the
    machine's places and the configured count, and never fewer than one — a
    machine too small for its own config still runs one lane rather than
    none. The caller opens the loop's window to this many lanes.
    """
    return max(1, min(placement.places, running_at_once))


__all__ = [
    "DEFAULT_LITERALS",
    "DURATION_KEYS",
    "DeliveryRequirements",
    "Limits",
    "LimitsError",
    "MachineResources",
    "Placement",
    "capacity_lanes",
    "parse_duration",
    "parse_limits",
    "places",
]
