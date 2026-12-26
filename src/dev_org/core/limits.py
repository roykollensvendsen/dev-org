"""What the loop does with its limits: how many lanes run, and how long an attempt gets.

The ``[limits]`` table itself (its keys, DEL-R11 defaults and parser) and the
:class:`Places` the machine holds live in the core's common part, in
:mod:`dev_org.core.places`, because the runtime reads them too and may import
only that part of the core (issue #3473, ADR-DEV-043). This module re-exports them, so
callers keep importing them from here, and adds the core's decisions on top:
the lane count, the refusal a full machine writes, and whether an issue that
keeps running to its time gets more time or a split.
"""

from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING

from dev_org.core.places import (
    DEFAULT_LITERALS,
    DURATION_KEYS,
    SIZE_KEYS,
    Limits,
    LimitsError,
    MachineLoad,
    Places,
    lane_hold,
    parse_duration,
    parse_limits,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: How many open, non-draft pull requests the board may hold before lanes only mend (issue #4671).
DEFAULT_OPEN_PR_LIMIT = 12

#: How long one git command may run before it is stopped (DEL-R51): a git call
#: that hangs must never stall a look, any more than a hung ``gh`` did (issue #485).
GIT_COMMAND_TIMEOUT_SECONDS = 120
#: How long one ``gh`` command may run before it is stopped (DEL-R51); the
#: loop then counts the GitHub read as unreachable (BOARD-R39).
GH_COMMAND_TIMEOUT_SECONDS = 30

__all__ = [
    "DEFAULT_LITERALS",
    "DEFAULT_OPEN_PR_LIMIT",
    "DURATION_KEYS",
    "GH_COMMAND_TIMEOUT_SECONDS",
    "GIT_COMMAND_TIMEOUT_SECONDS",
    "SIZE_KEYS",
    "Limits",
    "LimitsError",
    "MachineLoad",
    "Places",
    "attempt_time_for",
    "grooms_after_pick",
    "grooms_for",
    "keeps_running_to_time",
    "lane_hold",
    "lane_refusal",
    "lanes_for",
    "lanes_line",
    "load_line",
    "needs_split",
    "parse_duration",
    "parse_limits",
    "parse_open_pr_limit",
    "split_for_time",
    "test_workers_for",
    "time_verdict",
]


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


def grooms_for(places: Places | None, running_at_once: int, *, running: int) -> int:
    """How many issues one idle groom round may prepare: one per idle lane (issue #3673).

    On 24 December 8 lanes stood 46% busy while 48 issues waited for the ready
    label, and the groom prepared one issue a round. Each idle lane now asks
    for one, so the supply of ready work rises as fast as lanes stand free.

    On 25 December 9 lanes stood 48% busy while 47 issues waited for the
    ready label (issue #4169): a busy lane that finished found nothing ready,
    since only the lanes idle at that moment had asked. While any lane is
    idle, every lane now asks for its next issue, busy ones included.
    """
    lanes = lanes_for(places, running_at_once)
    return lanes if running < lanes else 0


def grooms_after_pick(places: Places | None, running_at_once: int, *, running: int) -> bool:
    """Whether a look that started deliveries left lanes idle for the groom (issue #4065).

    On 25 December 8 lanes stood 47% busy while 74 issues waited for the ready
    label: the groom ran only after a look that started nothing, so a look that
    started one delivery left the other lanes idle and groomed nothing.
    """
    return running < lanes_for(places, running_at_once)


#: An attempt that used at least this share of its time ran to its time (issue #1478).
RAN_TO_TIME_SHARE = 0.9
#: How many attempts in a row must run to their time before the loop acts.
RAN_TO_TIME_TIMES = 2
#: How much more time the next attempt gets once the pattern is seen.
MORE_TIME_FACTOR = 2
#: An attempt that ended this close to its whole time was stopped by the engine,
#: which ends a few seconds early (issue #3565: issue #3550 ran 1316 s of 1320 s).
#: Kept narrow: issue #2181's 1311 s of 1320 s was a near miss the loop let run again.
STOPPED_AT_TIME_S = 5


def keeps_running_to_time(
    durations_s: Sequence[int], budget_s: int, *, times: int = RAN_TO_TIME_TIMES
) -> bool:
    """Whether the last ``times`` attempts of one issue each ran to their time.

    ``durations_s`` are the issue's attempt durations, oldest first. One late
    attempt is chance; ``times`` in a row says the issue needs more time or a split.
    An attempt that ran past its whole time was stopped by the engine, so the
    last one doing so is enough on its own (issue #1570: issue #1542, 1475 s of 1320 s).
    So is one that ended within ``STOPPED_AT_TIME_S`` of it (issue #3565).
    """
    if budget_s <= 0 or times <= 0 or not durations_s:
        return False
    if durations_s[-1] >= max(budget_s - STOPPED_AT_TIME_S, budget_s * RAN_TO_TIME_SHARE):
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


def lanes_line(places: Places | None, running_at_once: int, *, held: int = 0) -> str:
    """Name the lane count and what set it, for the loop's start line and ``dev-org flow``.

    ``held`` is how many of those lanes a draining loop's deliveries still hold
    (issue #2550), named so the trace shows why a lane is not used.
    """
    lanes = lanes_for(places, running_at_once)
    if places is None or places.count >= running_at_once:
        line = f"{lanes} lane(s), set by running_at_once"
    else:
        line = f"{lanes} lane(s), set by {places.short} ({places.free} free)"
    return f"{line}; {held} held by the draining loop" if held else line


def test_workers_for(cores: int, lanes: int) -> int:
    """The test processes one delivery's check may run: the cores shared by the lanes (issue #4113).

    On 25 December four deliveries ran their tests at once on half of 12
    cores each, and the load stood at 26. Each lane now takes its own share
    of the cores, never below one process.
    """
    return max(1, cores // max(1, lanes))


def load_line(load_15min: float, cores: int) -> str:
    """Name the machine's 15-minute load beside its cores, for ``dev-org flow`` (issue #4113).

    A load above the core count for 15 minutes is what made time-bound tests
    fail for no fault of the change, so it is named as such.
    """
    line = f"load {load_15min:.1f} over 15 min on {cores} cores"
    return f"{line}, above the cores" if load_15min > cores else line


def parse_open_pr_limit(text: str) -> int:
    """Read ``open_pr_limit`` from the settings' ``[flow]`` table; absent keeps the default.

    A value that is not a whole number of at least one raises ``ValueError``.
    """
    flow = tomllib.loads(text).get("flow")
    if not isinstance(flow, dict):
        return DEFAULT_OPEN_PR_LIMIT
    value = flow.get("open_pr_limit", DEFAULT_OPEN_PR_LIMIT)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        message = f"[flow] open_pr_limit must be a whole number of at least 1, not {value!r}"
        raise ValueError(message)
    return value
