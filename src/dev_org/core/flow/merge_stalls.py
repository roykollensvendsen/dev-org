"""Merge-side stalls read from the merge pass's own records (issue #1750).

Each ``loop.merge`` record carries the pass's message, which names every PR
the pass looked at in queue order as ``#12 (why)``. Four stalls show in a
run of those messages, and each finding names the pull requests it covers:

- ``merge-conflict-at-head``: the first PR a pass names is in conflict while
  PRs behind it are green, so the queue waits on the conflict;
- ``merge-red-past-limit``: a ready PR named with failing checks on every
  pass for longer than the limit;
- ``merge-ready-passed-over``: a green, ready PR named but not merged on
  every pass for longer than the limit, outside a conflict at the head
  (issue #1775);
- ``merge-hold-put-back``: a PR held by the operator's hold label, then seen
  without it (the owner took it off), then held again.

It also hands back the stall watch's own ``flow.stalled`` records as trace
lines, so a finding can quote the line that shows it (issue #4333), and
finds those of a stall still open when a window starts (issue #4445).

The module only reads the records it is handed; it changes nothing.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

#: A PR the merge pass named, as its message writes it: ``#12 (why)``, or
#: ``#12 not updated, handed to its engine`` for a PR whose update on main
#: was refused, which is how the real pass names a conflict (18 Dec trace).
#: A reason may hold one bracket of its own, as ``required check(s) failed``
#: does: cut at that bracket, a red PR read as green (issue #3365).
_NAMED = re.compile(r"#(\d+) (?:\(((?:[^()]|\([^()]*\))+)\)|not updated, (handed to [^;]+))")

#: How long a ready PR may stay red before it counts as a stall: 30 minutes.
RED_LIMIT_S = 30 * 60

_CONFLICT = re.compile(r"conflict|dirty", re.IGNORECASE)
_RED = re.compile(r"\bred\b|fail|checks? (?:did not pass|refused)", re.IGNORECASE)
_HOLD = re.compile(r"needs:human|holds? back|\bhold\b|\bheld\b", re.IGNORECASE)
_NOT_READY = re.compile(r"\bdraft\b|partial", re.IGNORECASE)
_PENDING = re.compile(r"running|pending|queued", re.IGNORECASE)


@dataclass(frozen=True)
class MergeStall:
    """One merge-side stall: its kind, a summary, the PRs, the minutes, and the evidence."""

    kind: str
    summary: str
    subjects: tuple[str, ...]
    minutes: int
    evidence: Mapping[str, object]


@dataclass(frozen=True)
class _Pass:
    at: datetime
    named: tuple[tuple[str, str], ...]


def _named(text: str) -> list[tuple[str, str]]:
    """Each PR a pass message names, in order, with why; a refused update reads as a conflict."""
    return [
        (f"PR #{n}", why.strip() if why else f"conflict: not updated, {handed.strip()}")
        for n, why, handed in _NAMED.findall(text)
    ]


def _passes(
    records: Iterable[Mapping[str, object]], moment: Callable[[Mapping[str, object]], datetime | None]
) -> list[_Pass]:
    found = []
    for record in records:
        payload = record.get("payload")
        text = str(payload.get("pass") or "") if isinstance(payload, Mapping) else ""
        at = moment(record)
        if record.get("event_type") == "loop.merge" and at is not None:
            found.append(_Pass(at, tuple(_named(text))))
    return sorted(found, key=lambda one: one.at)


def _green(why: str) -> bool:
    return not any(rule.search(why) for rule in (_CONFLICT, _RED, _HOLD, _NOT_READY, _PENDING))


def _minutes(start: datetime, end: datetime) -> int:
    return max(int((end - start).total_seconds() // 60), 0)


def _conflict_at_head(passes: list[_Pass], until: datetime) -> list[MergeStall]:
    first: dict[str, datetime] = {}
    behind: dict[str, set[str]] = defaultdict(set)
    for one in passes:
        if not one.named or not _CONFLICT.search(one.named[0][1]):
            continue
        head = one.named[0][0]
        waiting = {pr for pr, why in one.named[1:] if _green(why)}
        if waiting:
            first.setdefault(head, one.at)
            behind[head] |= waiting
    return [
        MergeStall(
            "merge-conflict-at-head",
            f"{head} in conflict at the head of the merge queue; "
            f"green {', '.join(sorted(behind[head]))} waited behind it",
            (head, *sorted(behind[head])),
            _minutes(first[head], until),
            {"head": head, "behind": sorted(behind[head]), "since": first[head].isoformat()},
        )
        for head in sorted(first)
    ]


def _longest_runs(
    passes: list[_Pass], until: datetime, holds: Callable[[str], bool]
) -> dict[str, tuple[datetime, datetime, str]]:
    """Each PR's last unbroken run of passes whose reason ``holds``: start, end, and the reason."""
    since: dict[str, datetime] = {}
    last_run: dict[str, tuple[datetime, datetime, str]] = {}
    for one in passes:
        named = dict(one.named)
        for pr in [pr for pr in since if pr not in named or not holds(named[pr])]:
            del since[pr]
        for pr, why in one.named:
            if holds(why):
                last_run[pr] = (since.setdefault(pr, one.at), one.at, why)
    return {pr: (start, until if pr in since else last, why) for pr, (start, last, why) in last_run.items()}


def _red_past_limit(passes: list[_Pass], until: datetime, limit_s: int) -> list[MergeStall]:
    stalls = []
    runs = _longest_runs(passes, until, lambda why: bool(_RED.search(why)) and not _NOT_READY.search(why))
    for pr, (start, end, why) in sorted(runs.items()):
        if (end - start).total_seconds() > limit_s:
            summary = f"{pr} stayed red for {_minutes(start, end)} minutes while ready: {why}"
            evidence = {"since": start.isoformat(), "reason": why, "limit_s": limit_s}
            stalls.append(MergeStall("merge-red-past-limit", summary, (pr,), _minutes(start, end), evidence))
    return stalls


def _ready_passed_over(
    passes: list[_Pass], until: datetime, limit_s: int, covered: set[str]
) -> list[MergeStall]:
    """A green, ready PR the pass named but did not merge for longer than the limit (issue #1775)."""
    stalls = []
    for pr, (start, end, why) in sorted(_longest_runs(passes, until, _green).items()):
        if pr not in covered and (end - start).total_seconds() > limit_s:
            waited = _minutes(start, end)
            summary = f"{pr} was ready but passed over for {waited} minutes: {why}"
            evidence = {"since": start.isoformat(), "reason": why, "limit_s": limit_s}
            stalls.append(MergeStall("merge-ready-passed-over", summary, (pr,), waited, evidence))
    return stalls


def _hold_put_back(passes: list[_Pass], until: datetime) -> list[MergeStall]:
    state: dict[str, str] = {}
    put_back: dict[str, datetime] = {}
    for one in passes:
        for pr, why in one.named:
            held = bool(_HOLD.search(why))
            before = state.get(pr)
            if held and before == "freed":
                put_back.setdefault(pr, one.at)
            state[pr] = "held" if held else ("freed" if before in {"held", "freed"} else "seen")
    return [
        MergeStall(
            "merge-hold-put-back",
            f"{pr}'s hold label was put back after its owner removed it",
            (pr,),
            _minutes(at, until),
            {"put_back_at": at.isoformat()},
        )
        for pr, at in sorted(put_back.items())
    ]


def merge_stalls(
    records: Iterable[Mapping[str, object]],
    *,
    until: datetime,
    moment: Callable[[Mapping[str, object]], datetime | None],
    red_limit_s: int = RED_LIMIT_S,
) -> list[MergeStall]:
    """The merge-side stalls in the merge pass's records of one window."""
    passes = _passes(records, moment)
    conflicts = _conflict_at_head(passes, until)
    covered = {pr for stall in conflicts for pr in stall.subjects}
    return [
        *conflicts,
        *_red_past_limit(passes, until, red_limit_s),
        *_ready_passed_over(passes, until, red_limit_s, covered),
        *_hold_put_back(passes, until),
    ]


def _stall_key(record: Mapping[str, object]) -> tuple[str, str]:
    """The rule and subject a stall watch record names."""
    payload = record.get("payload")
    facts = payload if isinstance(payload, Mapping) else {}
    return str(facts.get("rule") or "unknown"), str(facts.get("subject") or "?")


def stalls_open_at(
    records: Iterable[Mapping[str, object]],
    since: datetime,
    *,
    moment: Callable[[Mapping[str, object]], datetime | None],
) -> list[Mapping[str, object]]:
    """The ``flow.stalled`` records written before ``since`` whose stall had not ended by then (issue #4445).

    The stall watch writes a stall once, when its limit passes. A long stall
    can so hold back every merge of a window that has no record of it.
    """
    earlier = [
        (at, record)
        for record in records
        if record.get("event_type") in {"flow.stalled", "flow.unstalled"}
        and (at := moment(record)) is not None
        and at < since
    ]
    still_open: dict[tuple[str, str], Mapping[str, object]] = {}
    for _at, record in sorted(earlier, key=lambda item: item[0]):
        if record.get("event_type") == "flow.stalled":
            still_open[_stall_key(record)] = record
        else:
            still_open.pop(_stall_key(record), None)
    return list(still_open.values())


#: The most trace lines one stalled subject quotes; the oldest come first.
LINES_MAX = 5


def stall_lines(records: Iterable[Mapping[str, object]]) -> dict[tuple[str, str], tuple[str, ...]]:
    """Each ``flow.stalled`` record as its trace line, by its rule and subject (issue #4333).

    A finding quotes these lines so its lesson can be replayed from the trace.
    """
    lines: dict[tuple[str, str], list[str]] = defaultdict(list)
    for record in records:
        payload = record.get("payload")
        if record.get("event_type") == "flow.stalled" and isinstance(payload, Mapping):
            lines[_stall_key(record)].append(json.dumps(dict(record), sort_keys=True, default=str))
    return {key: tuple(found[:LINES_MAX]) for key, found in lines.items()}


def stalls_in(
    window: Iterable[Mapping[str, object]], open_before: Iterable[Mapping[str, object]]
) -> list[Mapping[str, object]]:
    """The window's ``flow.stalled`` records, after those open before it that it does not name again."""
    named = [record for record in window if record.get("event_type") == "flow.stalled"]
    again = {_stall_key(record) for record in named}
    return [*(record for record in open_before if _stall_key(record) not in again), *named]


__all__ = [
    "LINES_MAX",
    "RED_LIMIT_S",
    "MergeStall",
    "merge_stalls",
    "stall_lines",
    "stalls_in",
    "stalls_open_at",
]
